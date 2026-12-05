"""On-demand LAN / Tailscale P2P Save Sync dialog (single screen, zero-click sharing).

One screen, two cards:
- This device: as soon as the dialog opens, the local LAN replica is prepared in the
  background and an ephemeral TLS 1.3 LanSyncServer starts automatically, showing the
  6-digit code, LAN/Tailscale IP:port and short device ID. It stops cleanly on close.
- Connect to another device: LAN peers are scanned automatically on open (or the user
  types an IP:port for Tailscale / restricted Wi-Fi), missing save revisions are exchanged
  into the local replica folder, and the standard Save Sync plan/conflict dialog opens.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..lan_sync import (
    PAIR_TIMEOUT_SECS,
    DiscoveredPeer,
    LanSyncActivity,
    LanSyncResult,
    LanSyncServer,
    discover_peers,
    forget_trusted_peer,
    get_local_ips,
    list_trusted_peers,
    prepare_lan_replica,
    probe_peer,
    sync_with_peer,
)
from ..play_monitor import running_game_prefixes
from ..save_sync import SyncGameTarget, _game_sync_folder
from ..save_sync_repo import device_label
from ..steam_vdf import DEFAULT_SAVES_DIR
from ..ui_cards import _dialog_parent, ask_yes_no, clamp_dialog_size, note_label, section_card
from ..ui_workers import SteamOpWorker

if TYPE_CHECKING:
    from ..ui import MainWindow

LAN_REPLICA_DIR = DEFAULT_SAVES_DIR / "lan_sync_replica"
# Between requests the other device may hash a 2 GiB save (well over a minute on slow storage).
SYNC_IDLE_SECS = 120.0


def _running_target_slugs(targets: list[SyncGameTarget], replica_root: Path) -> list[str]:
    running = running_game_prefixes(target.prefix_dir for target in targets)
    return list(dict.fromkeys(
        _game_sync_folder(replica_root, target.game_name, target.prefix_dir, target.game_dir)[0]
        for target in targets if target.prefix_dir in running
    ))


class _PairPrompt(QWidget):
    decided = Signal(bool)
    visibility = Signal(bool)  # lets the dialog hide the other card while a code is being compared

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.code = QLabel()
        self.code.setObjectName("PageTitle")
        layout.addWidget(self.code)
        buttons = QHBoxLayout()
        self.accept = QPushButton(tr("lan_sync.pair_accept"))
        cancel = QPushButton(tr("lan_sync.pair_cancel"))
        self.accept.setAutoDefault(False)
        cancel.setAutoDefault(False)
        self.accept.clicked.connect(lambda: self.decided.emit(True))
        cancel.clicked.connect(lambda: self.decided.emit(False))
        buttons.addWidget(self.accept)
        buttons.addWidget(cancel)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.hide()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.visibility.emit(True)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self.visibility.emit(False)

    def show_code(self, device: str, sas: str) -> None:
        self.message.setText(tr("lan_sync.pair_compare", device=device))
        self.code.setText(sas)
        self.code.show()
        self.accept.show()
        self.show()

    def show_waiting(self) -> None:
        self.message.setText(tr("lan_sync.pair_waiting"))
        self.code.hide()
        self.accept.hide()
        self.show()


@dataclass
class _PairDecision:
    device: str
    sas: str
    ready: threading.Event = field(default_factory=threading.Event)
    accepted: bool = False


class _ClientPairPrompt(_PairPrompt):
    requested = Signal(object)
    dismissed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._closed = threading.Event()
        self._decision: _PairDecision | None = None
        self.requested.connect(self._show_request, Qt.ConnectionType.QueuedConnection)
        self.dismissed.connect(self._hide_request, Qt.ConnectionType.QueuedConnection)
        self.decided.connect(self._finish_request)

    def confirm_sas(self, device: str, sas: str) -> bool:
        if self._closed.is_set():
            return False
        decision = _PairDecision(device, sas)
        try:
            self.requested.emit(decision)
            if decision.ready.wait(PAIR_TIMEOUT_SECS):
                return decision.accepted
            decision.ready.set()
            self.dismissed.emit(decision)
        except RuntimeError:
            # The dialog may have been destroyed while the worker was preparing the request.
            return False
        return False

    @Slot(object)
    def _show_request(self, decision: _PairDecision) -> None:
        if self._closed.is_set() or decision.ready.is_set():
            decision.ready.set()
            return
        self._decision = decision
        self.show_code(decision.device, decision.sas)

    @Slot(object)
    def _hide_request(self, decision: _PairDecision) -> None:
        if self._decision is decision:
            self._decision = None
            self.hide()

    @Slot(bool)
    def _finish_request(self, accepted: bool) -> None:
        decision = self._decision
        if decision is not None:
            self._hide_request(decision)
            decision.accepted = accepted
            decision.ready.set()

    def cancel_on_close(self) -> None:
        self._closed.set()
        self._finish_request(False)


def open_lan_sync_dialog(win: MainWindow) -> None:
    """Open the on-demand LAN / Tailscale P2P Save Sync dialog."""
    from .save_sync_dialog import collect_save_targets, open_save_sync_dialog

    def _sync_targets() -> list[SyncGameTarget]:
        return [
            SyncGameTarget(t.name, t.prefix_dir, t.game_dir, t.steam_appid, t.extra_dirs)
            for t in collect_save_targets(win)
        ]

    def _target_names(targets: list[SyncGameTarget]) -> dict[str, str]:
        return {
            _game_sync_folder(LAN_REPLICA_DIR, target.game_name, target.prefix_dir, target.game_dir)[0]:
            target.game_name
            for target in targets
        }

    def _targets_to_prepare(targets: list[SyncGameTarget]) -> tuple[list[SyncGameTarget], list[str]]:
        running = running_game_prefixes(target.prefix_dir for target in targets)
        return (
            [target for target in targets if target.prefix_dir not in running],
            list(dict.fromkeys(target.game_name for target in targets if target.prefix_dir in running)),
        )

    def _failure_list() -> QListWidget:
        widget = QListWidget()
        widget.setMaximumHeight(115)
        widget.setWordWrap(True)
        widget.setVisible(False)
        return widget

    def _show_failures(
        widget: QListWidget, failures: tuple[tuple[str, str], ...], names: dict[str, str],
    ) -> None:
        reasons = {
            "too_large": tr("lan_sync.failure_too_large"),
            "invalid_zip": tr("lan_sync.failure_invalid_zip"),
            "hash_mismatch": tr("lan_sync.failure_hash_mismatch"),
            "missing": tr("lan_sync.failure_missing"),
            "disk_full": tr("lan_sync.failure_disk_full"),
            "quota": tr("lan_sync.failure_quota"),
            "peer_limit": tr("lan_sync.failure_peer_limit"),
            "legacy_size": tr("lan_sync.failure_legacy_size"),
            "prepare": tr("lan_sync.failure_prepare"),
            "transfer": tr("lan_sync.failure_transfer"),
        }
        rows = [
            tr(
                "lan_sync.failure_item", game=names.get(slug) or slug,
                reason=reasons.get(reason, reasons["transfer"]),
            )
            for slug, reason in dict.fromkeys(failures)
        ]
        if rows != [widget.item(i).text() for i in range(widget.count())]:
            widget.clear()
            widget.addItems(rows)
        widget.setVisible(bool(rows))

    dlg = QDialog(_dialog_parent(win))
    dlg.setWindowTitle(tr("lan_sync.title"))
    clamp_dialog_size(dlg, 640, 560, win)

    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    intro_lbl = QLabel(tr("lan_sync.intro"))
    intro_lbl.setWordWrap(True)
    layout.addWidget(intro_lbl)
    open_other_lbl = note_label(tr("lan_sync.open_other_hint"), kind="WarningText")
    layout.addWidget(open_other_lbl)

    # --- Card 1: This device (auto-shared on open) ---
    share_card, s_lay, s_top = section_card(tr("lan_sync.card_this_device"))
    btn_new_code = QPushButton(tr("lan_sync.btn_new_code"))
    btn_new_code.setEnabled(False)
    s_top.addWidget(btn_new_code)

    selectable = Qt.TextInteractionFlag.TextSelectableByMouse
    lbl_code = QLabel("—")
    lbl_code.setObjectName("PageTitle")
    lbl_code.setTextInteractionFlags(selectable)
    lbl_addrs = QLabel("")
    lbl_addrs.setObjectName("MutedText")
    lbl_addrs.setWordWrap(True)
    lbl_addrs.setTextInteractionFlags(selectable)
    lbl_fp = QLabel("")
    lbl_fp.setObjectName("MutedText")
    lbl_fp.setTextInteractionFlags(selectable)

    s_form = QFormLayout()
    s_form.addRow(tr("lan_sync.code_label"), lbl_code)
    s_form.addRow(tr("lan_sync.addr_label"), lbl_addrs)
    s_form.addRow(tr("lan_sync.fp_label"), lbl_fp)
    s_lay.addLayout(s_form)
    lbl_share_stats = note_label(tr("lan_sync.preparing"))
    lbl_share_stats.setTextFormat(Qt.TextFormat.PlainText)
    s_lay.addWidget(lbl_share_stats)
    lbl_share_running = note_label("", kind="WarningText")
    lbl_share_running.setTextFormat(Qt.TextFormat.PlainText)
    lbl_share_running.hide()
    s_lay.addWidget(lbl_share_running)
    share_failures = _failure_list()
    s_lay.addWidget(share_failures)
    host_prompt = _PairPrompt()
    s_lay.addWidget(host_prompt)
    btn_apply_received = QPushButton(tr("lan_sync.btn_apply_received"))
    btn_apply_received.setObjectName("primaryBtn")
    btn_apply_received.setVisible(False)
    s_lay.addWidget(btn_apply_received, 0, Qt.AlignmentFlag.AlignRight)
    layout.addWidget(share_card)

    # --- Card 2: Connect to another device (auto-scanned on open) ---
    connect_card, c_lay, c_top = section_card(tr("lan_sync.card_connect"))
    btn_forget = QPushButton(tr("lan_sync.btn_forget"))
    btn_forget.setEnabled(False)
    c_top.addWidget(btn_forget)
    btn_scan = QPushButton(tr("lan_sync.btn_scan"))
    c_top.addWidget(btn_scan)

    peers_list = QListWidget()
    peers_list.setObjectName("lan_peers")
    peers_list.setAccessibleName(tr("lan_sync.card_connect"))
    peers_list.setMaximumHeight(100)
    peers_list.setWordWrap(True)
    peers_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    c_lay.addWidget(peers_list)

    form = QFormLayout()
    inp_addr = QLineEdit()
    inp_addr.setPlaceholderText(tr("lan_sync.addr_placeholder"))
    inp_code = QLineEdit()
    inp_code.setPlaceholderText("123-456")
    inp_code.setMaxLength(12)
    form.addRow(tr("lan_sync.addr_label"), inp_addr)
    form.addRow(tr("lan_sync.code_label"), inp_code)
    c_lay.addLayout(form)

    lbl_connect_status = note_label("")
    lbl_connect_status.setTextFormat(Qt.TextFormat.PlainText)
    c_lay.addWidget(lbl_connect_status)
    connect_failures = _failure_list()
    c_lay.addWidget(connect_failures)
    btn_review_partial = QPushButton(tr("lan_sync.btn_apply_received"))
    btn_review_partial.setVisible(False)
    c_lay.addWidget(btn_review_partial, 0, Qt.AlignmentFlag.AlignRight)
    client_prompt = _ClientPairPrompt()
    c_lay.addWidget(client_prompt)

    # While a code is being compared, show only that card: nothing else needs attention, and on a
    # small screen (Steam Deck) the prompt would otherwise be squeezed between the other widgets.
    def _fit_height() -> None:
        # Shrink/grow with the cards shown, keeping the width the user chose.
        if state["open"]:
            dlg.resize(dlg.width(), dlg.sizeHint().height())

    def _host_prompt_visible(shown: bool) -> None:
        connect_card.setVisible(not shown)
        QTimer.singleShot(0, dlg, _fit_height)

    def _client_prompt_visible(shown: bool) -> None:
        share_card.setVisible(not shown)
        peers_list.setVisible(not shown)
        lbl_connect_status.setVisible(not shown)
        connect_failures.setVisible(not shown and connect_failures.count() > 0)
        QTimer.singleShot(0, dlg, _fit_height)

    host_prompt.visibility.connect(_host_prompt_visible)

    client_prompt.visibility.connect(_client_prompt_visible)

    btn_connect = QPushButton(tr("lan_sync.btn_connect"))
    btn_connect.setObjectName("primaryBtn")
    c_lay.addWidget(btn_connect, 0, Qt.AlignmentFlag.AlignRight)
    layout.addWidget(connect_card, 1)

    # Footer
    foot = QHBoxLayout()
    foot.addStretch(1)
    btn_close = QPushButton(tr("configure.btn_close"))
    btn_close.clicked.connect(dlg.reject)
    foot.addWidget(btn_close)
    layout.addLayout(foot)

    server_box: list[LanSyncServer | None] = [None]
    displayed_pair = ("", False)
    state = {
        "open": True,
        "preparing": False,
        "scanning": False,
        "opened_review": False,
        "auto_review_scheduled": False,
        "connect_finished": False,
    }
    peers_by_key: dict[str, DiscoveredPeer] = {}
    share_prep_failures: tuple[tuple[str, str], ...] = ()
    share_game_names: dict[str, str] = {}
    peer_running: dict[str, str] = {}
    stats_timer = QTimer(dlg)
    stats_timer.setInterval(300)
    rescan_timer = QTimer(dlg)
    rescan_timer.setInterval(6000)

    def _stop_server() -> None:
        nonlocal displayed_pair
        displayed_pair = ("", False)
        host_prompt.hide()
        stats_timer.stop()
        rescan_timer.stop()
        srv = server_box[0]
        if srv is not None:
            server_box[0] = None
            srv.stop()

    def _open_received_review() -> None:
        if not state["open"] or state["opened_review"] or state["preparing"] or win._closing_pending:
            return
        state["opened_review"] = True
        dlg.accept()
        open_save_sync_dialog(win, folder_override=LAN_REPLICA_DIR, peer_running=peer_running)

    btn_apply_received.clicked.connect(_open_received_review)
    btn_review_partial.clicked.connect(_open_received_review)

    def _interrupted(act: LanSyncActivity) -> bool:
        # The client never sent /sync-complete. Only call it abandoned when no request is in
        # flight (long transfers keep one open) and the server has been quiet for a while.
        return (
            act.state == "syncing" and act.active_requests == 0
            and time.monotonic() - act.updated_at >= SYNC_IDLE_SECS
        )

    def _auto_review_received() -> None:
        srv = server_box[0]
        if srv is not None and not share_prep_failures and not state["preparing"]:
            activity = srv.activity
            if (
                activity.state == "completed" and not activity.failures
            ) or (_interrupted(activity) and activity.recv > 0):
                _open_received_review()
                return
        state["auto_review_scheduled"] = False

    def _update_stats() -> None:
        nonlocal displayed_pair
        srv = server_box[0]
        if srv is None or not state["open"]:
            return
        act = srv.activity
        pending = (act.pending_pair_id, act.pending_pair_accepted)
        if pending != displayed_pair:
            displayed_pair = pending
            if act.pending_pair_accepted:
                host_prompt.show_waiting()
            elif act.pending_pair_id:
                host_prompt.show_code(act.pending_peer_device, act.pending_sas)
            else:
                host_prompt.hide()
        peer = act.peer_device or tr("lan_sync.unknown_peer")
        btn_apply_received.setVisible(act.recv > 0)
        failures = share_prep_failures + act.failures
        _show_failures(share_failures, failures, dict(act.game_names) | share_game_names)
        if act.state == "completed":
            if failures:
                lbl_share_stats.setText(
                    tr("lan_sync.partial", device=peer, pulled=act.recv, pushed=act.sent)
                )
                return
            if act.recv > 0:
                lbl_share_stats.setText(
                    tr("lan_sync.share_completed_recv", device=peer, recv=act.recv, sent=act.sent)
                )
                if (
                    not state["auto_review_scheduled"] and not state["preparing"]
                    and not act.pending_pair_id
                ):
                    state["auto_review_scheduled"] = True
                    QTimer.singleShot(450, dlg, _auto_review_received)
            else:
                lbl_share_stats.setText(
                    tr("lan_sync.share_completed_sent", device=peer, sent=act.sent)
                )
        elif _interrupted(act):
            lbl_share_stats.setText(tr("lan_sync.interrupted", recv=act.recv))
            if (
                act.recv > 0 and not state["auto_review_scheduled"] and not state["preparing"]
                and not act.pending_pair_id
            ):
                state["auto_review_scheduled"] = True
                QTimer.singleShot(450, dlg, _auto_review_received)
        elif act.state == "syncing":
            lbl_share_stats.setText(
                tr("lan_sync.share_syncing", device=peer, sent=act.sent, recv=act.recv)
            )
        elif act.sent or act.recv:
            lbl_share_stats.setText(tr("lan_sync.share_stats", sent=act.sent, recv=act.recv))
        else:
            lbl_share_stats.setText(
                tr("lan_sync.prepare_partial") if failures else tr("lan_sync.share_waiting")
            )

    stats_timer.timeout.connect(_update_stats)

    def _decide_host_pair(accepted: bool) -> None:
        srv = server_box[0]
        pair_id, _accepted = displayed_pair
        if srv is not None and pair_id:
            srv.confirm_pairing(pair_id, accepted)
            _update_stats()

    host_prompt.decided.connect(_decide_host_pair)

    def _set_preparing(busy: bool) -> None:
        # The connect job also writes the replica; never run both preparations at once.
        state["preparing"] = busy
        btn_new_code.setEnabled(not busy)
        btn_connect.setEnabled(not busy)

    def _start_share() -> None:
        nonlocal share_game_names, share_prep_failures
        if state["preparing"] or not state["open"]:
            return
        _stop_server()
        share_prep_failures = ()
        share_game_names = {}
        _show_failures(share_failures, (), {})
        btn_apply_received.setVisible(False)
        state["auto_review_scheduled"] = False
        lbl_code.setText("—")
        lbl_addrs.setText("")
        lbl_fp.setText("")
        lbl_share_stats.setText(tr("lan_sync.preparing"))
        lbl_share_running.hide()
        _set_preparing(True)
        targets = _sync_targets()

        def _prepare() -> tuple[tuple[tuple[str, str], ...], list[str]]:
            to_prepare, running = _targets_to_prepare(targets)
            _, failures = prepare_lan_replica(to_prepare, LAN_REPLICA_DIR)
            return failures, running

        prep_worker = SteamOpWorker(_prepare)
        win._track_worker(prep_worker)

        def _start_after_prep(result: tuple[tuple[tuple[str, str], ...], list[str]]) -> None:
            nonlocal share_prep_failures, share_game_names
            if not state["open"] or win._closing_pending:
                return
            _set_preparing(False)
            share_prep_failures, running = result
            lbl_share_running.setText("\n".join(tr("lan_sync.share_game_running", name=name) for name in running))
            lbl_share_running.setVisible(bool(running))
            share_game_names = _target_names(targets)
            _show_failures(share_failures, share_prep_failures, share_game_names)
            try:
                srv = LanSyncServer(
                    LAN_REPLICA_DIR, running_slugs=lambda: _running_target_slugs(targets, LAN_REPLICA_DIR),
                )
                srv.start()
            except Exception as exc:
                lbl_share_stats.setText(str(exc))
                return
            server_box[0] = srv
            lbl_code.setText(srv.formatted_code)
            ips = get_local_ips() or ["127.0.0.1"]
            lbl_addrs.setText("\n".join(f"{ip}:{srv.port}" for ip in ips))
            lbl_fp.setText(srv.short_fp)
            _update_stats()
            stats_timer.start()

        def _prep_failed(err: str) -> None:
            if not state["open"]:
                return
            _set_preparing(False)
            lbl_share_stats.setText(str(err))

        prep_worker.finished_ok.connect(_start_after_prep)
        prep_worker.failed.connect(_prep_failed)
        prep_worker.start()

    btn_new_code.clicked.connect(_start_share)

    def _scan_peers(*, silent: bool = False) -> None:
        if not state["open"] or state["scanning"] or (silent and state["preparing"]):
            return
        state["scanning"] = True
        btn_scan.setEnabled(False)
        if not silent:
            lbl_connect_status.setText(tr("lan_sync.scanning"))
        worker = SteamOpWorker(lambda: discover_peers(timeout=2.0))
        win._track_worker(worker)

        def _done(result: object) -> None:
            state["scanning"] = False
            if not state["open"]:
                return
            btn_scan.setEnabled(True)
            peers = result if isinstance(result, list) else []
            trusted = list_trusted_peers()
            srv = server_box[0]
            peers_list.clear()
            peers_by_key.clear()
            for p in peers:
                if not isinstance(p, DiscoveredPeer):
                    continue
                if srv is not None and (
                    (p.device_id and p.device_id == srv.device_id)
                    or (srv.cert_fp and p.cert_fp == srv.cert_fp)
                ):
                    continue
                key = f"{p.host}:{p.port}"
                peers_by_key[key] = p
                has_saved = bool(p.device_id and p.device_id in trusted)
                is_paired = bool(has_saved and trusted[p.device_id].get("cert_fp"))
                badge = (
                    f"  ·  {tr('lan_sync.paired_badge')}"
                    if is_paired
                    else (f"  ·  {tr('lan_sync.repair_badge')}" if has_saved else "")
                )
                item = QListWidgetItem(f"{p.device}  ({key}  ·  ID {p.short_fp}{badge})")
                item.setData(Qt.ItemDataRole.UserRole, key)
                peers_list.addItem(item)
            btn_forget.setEnabled(False)
            if peers_by_key:
                rescan_timer.stop()
                if not state["preparing"] and not state["connect_finished"]:
                    lbl_connect_status.setText(tr("lan_sync.peers_found", count=len(peers_by_key)))
            else:
                empty_item = QListWidgetItem(tr("lan_sync.peers_empty_item"))
                empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
                peers_list.addItem(empty_item)
                if not silent and not state["preparing"]:
                    lbl_connect_status.setText(tr("lan_sync.peers_none"))
                if not state["preparing"] and not rescan_timer.isActive():
                    rescan_timer.start()

        def _scan_fail(err: str) -> None:
            state["scanning"] = False
            if not state["open"]:
                return
            btn_scan.setEnabled(True)
            lbl_connect_status.setText(str(err))

        worker.finished_ok.connect(_done)
        worker.failed.connect(_scan_fail)
        worker.start()

    rescan_timer.timeout.connect(lambda: _scan_peers(silent=True))

    def _on_peer_selected() -> None:
        item = peers_list.currentItem()
        if item is None:
            btn_forget.setEnabled(False)
            inp_code.setPlaceholderText("123-456")
            return
        key = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not key:
            btn_forget.setEnabled(False)
            return
        inp_addr.setText(key)
        peer = peers_by_key.get(key)
        trusted = list_trusted_peers()
        has_saved = bool(peer and peer.device_id and peer.device_id in trusted)
        is_paired = bool(has_saved and peer is not None and trusted[peer.device_id].get("cert_fp"))
        btn_forget.setEnabled(has_saved)
        if is_paired:
            inp_code.clear()
            inp_code.setPlaceholderText(tr("lan_sync.code_optional_paired"))
        else:
            inp_code.setPlaceholderText("123-456")
            inp_code.setFocus()

    def _forget_selected() -> None:
        item = peers_list.currentItem()
        if item is None:
            return
        key = str(item.data(Qt.ItemDataRole.UserRole) or "")
        peer = peers_by_key.get(key)
        if peer is None or not peer.device_id:
            return
        if not ask_yes_no(dlg, tr("lan_sync.forget_confirm", device=peer.device)):
            return
        if forget_trusted_peer(peer.device_id):
            item.setText(f"{peer.device}  ({key}  ·  ID {peer.short_fp})")
            btn_forget.setEnabled(False)
            inp_code.setPlaceholderText("123-456")
            lbl_connect_status.setText(tr("lan_sync.forgotten", device=peer.device))

    peers_list.itemSelectionChanged.connect(_on_peer_selected)
    btn_forget.clicked.connect(_forget_selected)
    btn_scan.clicked.connect(lambda: _scan_peers())

    def _connect_and_sync() -> None:
        if state["preparing"]:
            return
        addr = inp_addr.text().strip()
        code = inp_code.text().strip()
        if ":" not in addr:
            lbl_connect_status.setText(tr("lan_sync.err_addr"))
            return
        host, _, port_str = addr.rpartition(":")
        try:
            port = int(port_str)
        except ValueError:
            lbl_connect_status.setText(tr("lan_sync.err_addr"))
            return
        _set_preparing(True)
        state["connect_finished"] = False
        _show_failures(connect_failures, (), {})
        btn_review_partial.setVisible(False)
        lbl_connect_status.setText(tr("lan_sync.syncing"))
        known_peer = peers_by_key.get(addr)
        targets = _sync_targets()

        prep_failures: tuple[tuple[str, str], ...] = ()

        def _job(to_prepare: list[SyncGameTarget]) -> LanSyncResult:
            nonlocal prep_failures
            _published, prep_failures = prepare_lan_replica(to_prepare, LAN_REPLICA_DIR)
            peer = known_peer if known_peer is not None else probe_peer(host.strip(), port)
            return sync_with_peer(peer, code, Path(LAN_REPLICA_DIR), confirm_sas=client_prompt.confirm_sas)

        def _ok(res: object) -> None:
            if not state["open"]:
                return
            _set_preparing(False)
            if not isinstance(res, LanSyncResult):
                return
            state["connect_finished"] = True
            for slug, device in list(peer_running.items()):
                if device == res.peer_device:
                    del peer_running[slug]
            peer_running.update((slug, res.peer_device) for slug in res.peer_running)
            failures = prep_failures + res.failures
            if failures:
                lbl_connect_status.setText(
                    tr("lan_sync.partial", device=res.peer_device, pulled=res.pulled, pushed=res.pushed)
                )
                _show_failures(connect_failures, failures, dict(res.peer_game_names) | _target_names(targets))
                btn_review_partial.setVisible(res.pulled > 0)
                _fit_height()
                return
            _open_received_review()

        def _fail(err: str) -> None:
            if not state["open"]:
                return
            _set_preparing(False)
            state["connect_finished"] = True
            lbl_connect_status.setText(err)
            _show_failures(connect_failures, prep_failures, _target_names(targets))
            _fit_height()

        def _after_check(result: tuple[list[SyncGameTarget], list[str]]) -> None:
            if not state["open"] or win._closing_pending:
                return
            to_prepare, running = result
            if running and not ask_yes_no(
                dlg, tr("lan_sync.local_running", games="\n".join(running), device=device_label()),
            ):
                _set_preparing(False)
                lbl_connect_status.setText(tr("lan_sync.prepare_cancelled"))
                return
            if not state["open"] or win._closing_pending:
                return
            rescan_timer.stop()
            worker = SteamOpWorker(lambda: _job(to_prepare))
            win._track_worker(worker)
            worker.finished_ok.connect(_ok)
            worker.failed.connect(_fail)
            worker.start()

        check = SteamOpWorker(lambda: _targets_to_prepare(targets))
        win._track_worker(check)
        check.finished_ok.connect(_after_check)
        check.failed.connect(_fail)
        check.start()

    btn_connect.clicked.connect(_connect_and_sync)
    inp_code.returnPressed.connect(_connect_and_sync)

    def _on_finished(_result: int) -> None:
        state["open"] = False
        client_prompt.cancel_on_close()
        srv = server_box[0]
        recv = srv.stats[1] if srv is not None else 0
        _stop_server()
        if recv > 0 and not state["opened_review"] and not state["preparing"] and not win._closing_pending:
            QTimer.singleShot(0, lambda: open_save_sync_dialog(
                win, folder_override=LAN_REPLICA_DIR, peer_running=peer_running,
            ))

    dlg.finished.connect(_on_finished)
    QTimer.singleShot(0, _start_share)
    QTimer.singleShot(100, _scan_peers)
    dlg.exec()
