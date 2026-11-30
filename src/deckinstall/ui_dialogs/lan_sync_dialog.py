"""On-demand LAN / Tailscale P2P Save Sync dialog.

Lets the user either:
- Share this device: starts an ephemeral TLS 1.3 LanSyncServer, shows the 6-digit code,
  certificate short fingerprint and LAN/Tailscale IP:port, and stops cleanly on close.
- Connect to another device: auto-discovers LAN peers (or accepts manual IP:port for
  Tailscale / restricted Wi-Fi), exchanges missing save revisions into the local sync
  replica folder, and immediately opens the existing Save Sync plan/conflict dialog.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..lan_sync import (
    DiscoveredPeer,
    LanSyncResult,
    LanSyncServer,
    discover_peers,
    get_local_ips,
    prepare_lan_replica,
    probe_peer,
    sync_with_peer,
)
from ..save_sync import SyncGameTarget
from ..steam_vdf import DEFAULT_SAVES_DIR
from ..ui_cards import _dialog_parent, clamp_dialog_size, note_label
from ..ui_workers import SteamOpWorker

if TYPE_CHECKING:
    from ..ui import MainWindow

LAN_REPLICA_DIR = DEFAULT_SAVES_DIR / "lan_sync_replica"


def open_lan_sync_dialog(win: MainWindow) -> None:
    """Open the on-demand LAN / Tailscale P2P Save Sync dialog."""
    from .save_sync_dialog import collect_save_targets, open_save_sync_dialog

    def _sync_targets() -> list[SyncGameTarget]:
        return [
            SyncGameTarget(t.name, t.prefix_dir, t.game_dir, t.steam_appid, t.extra_dirs)
            for t in collect_save_targets(win)
        ]

    dlg = QDialog(_dialog_parent(win))
    dlg.setWindowTitle(tr("lan_sync.title"))
    clamp_dialog_size(dlg, 640, 500, win)

    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    layout.addWidget(note_label(tr("lan_sync.intro")))

    tabs = QTabWidget()
    layout.addWidget(tabs, 1)

    # --- Tab 1: Connect to another device ---
    connect_tab = QWidget()
    c_lay = QVBoxLayout(connect_tab)
    c_lay.setSpacing(8)

    peer_row = QHBoxLayout()
    peer_row.addWidget(QLabel(tr("lan_sync.peers_label")))
    peer_row.addStretch(1)
    btn_scan = QPushButton(tr("lan_sync.btn_scan"))
    peer_row.addWidget(btn_scan)
    c_lay.addLayout(peer_row)

    peers_list = QListWidget()
    peers_list.setMaximumHeight(130)
    c_lay.addWidget(peers_list)

    form = QFormLayout()
    inp_addr = QLineEdit()
    inp_addr.setPlaceholderText("192.168.x.x:port  (or Tailscale IP:port)")
    inp_code = QLineEdit()
    inp_code.setPlaceholderText("123-456")
    inp_code.setMaxLength(12)
    form.addRow(tr("lan_sync.addr_label"), inp_addr)
    form.addRow(tr("lan_sync.code_label"), inp_code)
    c_lay.addLayout(form)

    lbl_connect_status = note_label("")
    c_lay.addWidget(lbl_connect_status)

    btn_connect = QPushButton(tr("lan_sync.btn_connect"))
    btn_connect.setObjectName("primaryBtn")
    c_lay.addWidget(btn_connect, 0, Qt.AlignmentFlag.AlignRight)
    tabs.addTab(connect_tab, tr("lan_sync.tab_connect"))

    # --- Tab 2: Share this device ---
    share_tab = QWidget()
    s_lay = QVBoxLayout(share_tab)
    s_lay.setSpacing(10)
    s_lay.addWidget(note_label(tr("lan_sync.share_hint")))

    lbl_code = QLabel("—")
    lbl_code.setObjectName("PageTitle")
    lbl_code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl_addrs = QLabel("")
    lbl_addrs.setObjectName("MutedText")
    lbl_addrs.setWordWrap(True)
    lbl_addrs.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl_fp = QLabel("")
    lbl_fp.setObjectName("MutedText")
    lbl_share_stats = note_label("")

    s_form = QFormLayout()
    s_form.addRow(tr("lan_sync.code_label"), lbl_code)
    s_form.addRow(tr("lan_sync.addr_label"), lbl_addrs)
    s_form.addRow(tr("lan_sync.fp_label"), lbl_fp)
    s_lay.addLayout(s_form)
    s_lay.addWidget(lbl_share_stats)

    btn_share = QPushButton(tr("lan_sync.btn_start_share"))
    btn_share.setObjectName("primaryBtn")
    s_lay.addWidget(btn_share, 0, Qt.AlignmentFlag.AlignRight)
    s_lay.addStretch(1)
    tabs.addTab(share_tab, tr("lan_sync.tab_share"))

    # Footer
    foot = QHBoxLayout()
    foot.addStretch(1)
    btn_close = QPushButton(tr("configure.btn_close"))
    btn_close.clicked.connect(dlg.reject)
    foot.addWidget(btn_close)
    layout.addLayout(foot)

    server_box: list[LanSyncServer | None] = [None]
    peers_by_key: dict[str, DiscoveredPeer] = {}
    stats_timer = QTimer(dlg)
    stats_timer.setInterval(1000)

    def _stop_server() -> None:
        stats_timer.stop()
        srv = server_box[0]
        if srv is not None:
            server_box[0] = None
            srv.stop()
        btn_share.setText(tr("lan_sync.btn_start_share"))
        lbl_code.setText("—")
        lbl_addrs.setText("")
        lbl_fp.setText("")

    def _update_stats() -> None:
        srv = server_box[0]
        if srv is not None:
            sent, recv = srv.stats
            lbl_share_stats.setText(tr("lan_sync.share_stats", sent=sent, recv=recv))

    stats_timer.timeout.connect(_update_stats)

    def _toggle_share() -> None:
        if server_box[0] is not None:
            _stop_server()
            lbl_share_stats.setText("")
            return
        btn_share.setEnabled(False)
        lbl_share_stats.setText(tr("lan_sync.syncing"))
        targets = _sync_targets()
        prep_worker = SteamOpWorker(lambda: prepare_lan_replica(targets, Path(LAN_REPLICA_DIR)))
        win._track_worker(prep_worker)

        def _start_after_prep(_published: object) -> None:
            btn_share.setEnabled(True)
            if not dlg.isVisible():
                return
            try:
                srv = LanSyncServer(LAN_REPLICA_DIR)
                srv.start()
            except Exception as exc:
                QMessageBox.warning(dlg, tr("lan_sync.title"), str(exc))
                lbl_share_stats.setText("")
                return
            server_box[0] = srv
            lbl_code.setText(srv.formatted_code)
            ips = get_local_ips() or ["127.0.0.1"]
            lbl_addrs.setText("  ·  ".join(f"{ip}:{srv.port}" for ip in ips))
            lbl_fp.setText(srv.short_fp)
            lbl_share_stats.setText(tr("lan_sync.share_waiting"))
            btn_share.setText(tr("lan_sync.btn_stop_share"))
            stats_timer.start()

        def _prep_failed(err: str) -> None:
            btn_share.setEnabled(True)
            lbl_share_stats.setText(str(err))

        prep_worker.finished_ok.connect(_start_after_prep)
        prep_worker.failed.connect(_prep_failed)
        prep_worker.start()

    btn_share.clicked.connect(_toggle_share)

    def _scan_peers() -> None:
        btn_scan.setEnabled(False)
        lbl_connect_status.setText(tr("lan_sync.scanning"))
        worker = SteamOpWorker(lambda: discover_peers(timeout=2.0))
        win._track_worker(worker)

        def _done(result: object) -> None:
            btn_scan.setEnabled(True)
            peers = result if isinstance(result, list) else []
            peers_list.clear()
            peers_by_key.clear()
            for p in peers:
                if not isinstance(p, DiscoveredPeer):
                    continue
                key = f"{p.host}:{p.port}"
                peers_by_key[key] = p
                item = QListWidgetItem(f"{p.device}  ({key}  ·  ID {p.short_fp})")
                item.setData(Qt.ItemDataRole.UserRole, key)
                peers_list.addItem(item)
            lbl_connect_status.setText(
                tr("lan_sync.peers_found", count=len(peers_by_key)) if peers_by_key else tr("lan_sync.peers_none")
            )

        def _scan_fail(err: str) -> None:
            btn_scan.setEnabled(True)
            lbl_connect_status.setText(str(err))

        worker.finished_ok.connect(_done)
        worker.failed.connect(_scan_fail)
        worker.start()

    def _on_peer_selected() -> None:
        item = peers_list.currentItem()
        if item is not None:
            key = str(item.data(Qt.ItemDataRole.UserRole) or "")
            if key:
                inp_addr.setText(key)

    peers_list.itemSelectionChanged.connect(_on_peer_selected)
    btn_scan.clicked.connect(_scan_peers)

    def _connect_and_sync() -> None:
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
        btn_connect.setEnabled(False)
        lbl_connect_status.setText(tr("lan_sync.syncing"))
        known_peer = peers_by_key.get(addr)
        targets = _sync_targets()

        def _job() -> LanSyncResult:
            prepare_lan_replica(targets, Path(LAN_REPLICA_DIR))
            peer = known_peer if known_peer is not None else probe_peer(host.strip(), port)
            return sync_with_peer(peer, code, Path(LAN_REPLICA_DIR))

        worker = SteamOpWorker(_job)
        win._track_worker(worker)

        def _ok(res: object) -> None:
            btn_connect.setEnabled(True)
            if not isinstance(res, LanSyncResult):
                return
            lbl_connect_status.setText(
                tr("lan_sync.done", device=res.peer_device, pulled=res.pulled, pushed=res.pushed)
            )
            # Point the standard folder Save Sync at the local LAN replica so conflicts/restores use one UI.
            win.settings.setValue("saves/sync_dir", str(LAN_REPLICA_DIR))
            dlg.accept()
            open_save_sync_dialog(win)

        def _fail(err: str) -> None:
            btn_connect.setEnabled(True)
            lbl_connect_status.setText(err)

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_fail)
        worker.start()

    btn_connect.clicked.connect(_connect_and_sync)
    dlg.finished.connect(lambda _r: _stop_server())
    QTimer.singleShot(100, _scan_peers)
    dlg.exec()
