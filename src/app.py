from __future__ import annotations

import ctypes
import math
import os
import subprocess
import time
import random
from dataclasses import dataclass
from functools import partial

from PySide6.QtCore import QItemSelectionModel, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .adb_client import (
    AdbError,
    clear_proxy,
    launch_scrcpy,
    list_devices,
    set_proxy,
    connect_college_proxy,
    set_wifi,
    connect_wifi,
    open_facebook,
    open_link,
    input_text,
    swipe,
    tap,
    keyevent,
    follow_facebook_page,
    join_facebook_group,
    get_fb_info,
)
from .models import DeviceInfo
from .profiles import ProfileStore


if os.name == "nt":
    USER32 = ctypes.windll.user32
    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    SW_SHOW = 5
    SW_HIDE = 0
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOZORDER = 0x0004
    SWP_FRAMECHANGED = 0x0020
    WS_CHILD = 0x40000000
    WS_CAPTION = 0x00C00000
    WS_THICKFRAME = 0x00040000
    WS_MINIMIZEBOX = 0x00020000
    WS_MAXIMIZEBOX = 0x00010000
    WS_SYSMENU = 0x00080000
    WS_POPUP = 0x80000000
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_TOOLWINDOW = 0x00000080


def _enum_windows() -> list[int]:
    if os.name != "nt":
        return []
    hwnds: list[int] = []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _callback(hwnd, _lparam):
        hwnds.append(int(hwnd))
        return True

    USER32.EnumWindows(enum_proc(_callback), 0)
    return hwnds


def _window_text(hwnd: int) -> str:
    if os.name != "nt":
        return ""
    buffer = ctypes.create_unicode_buffer(512)
    USER32.GetWindowTextW(hwnd, buffer, len(buffer))
    return buffer.value


def _window_pid(hwnd: int) -> int:
    if os.name != "nt":
        return 0
    pid = ctypes.c_uint(0)
    USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _find_scrcpy_window(serial: str, pid: int = 0) -> int | None:
    if os.name != "nt":
        return None
    for hwnd in _enum_windows():
        if not USER32.IsWindowVisible(hwnd):
            continue
        title = _window_text(hwnd)
        if serial not in title:
            continue
        if pid and _window_pid(hwnd) != pid:
            continue
        return hwnd
    return None


def _reparent_window(hwnd: int, parent_hwnd: int) -> None:
    if os.name != "nt":
        return
    style = USER32.GetWindowLongW(hwnd, GWL_STYLE)
    style = style | WS_CHILD
    style = style & ~(WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU | WS_POPUP)
    USER32.SetWindowLongW(hwnd, GWL_STYLE, style)

    # Remove taskbar button for embedded scrcpy windows.
    ex_style = USER32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    ex_style = (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    USER32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)

    USER32.SetParent(hwnd, parent_hwnd)
    USER32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
    USER32.ShowWindow(hwnd, SW_HIDE)
    USER32.ShowWindow(hwnd, SW_SHOW)


def _move_window(hwnd: int, width: int, height: int) -> None:
    if os.name != "nt":
        return
    USER32.MoveWindow(hwnd, 0, 0, width, height, True)


@dataclass
class ScreenSlot:
    serial: str
    root: QFrame
    host: QFrame
    title: QLabel
    status: QLabel
    refresh_btn: QPushButton
    close_btn: QPushButton
    base_w: int
    base_h: int


class TaskThread(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, func) -> None:
        super().__init__()
        self.func = func

    def run(self) -> None:
        try:
            result = self.func()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)

class FarmConfigDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Tương tác & Nuôi nick Facebook")
        self.resize(550, 600)
        
        self.setStyleSheet("""
            QDialog {
                background-color: #0f172a;
            }
            QWidget {
                color: #e5e7eb;
                font-family: "Segoe UI";
                font-size: 13px;
            }
            QGroupBox {
                font-weight: bold;
                border: 1px solid #334155;
                border-radius: 8px;
                margin-top: 16px;
                padding-top: 16px;
                background-color: #1e293b;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 12px;
                padding: 0 6px;
                color: #38bdf8;
            }
            QLineEdit, QTextEdit, QSpinBox {
                background-color: #0b1220;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 8px;
            }
            QLineEdit:focus, QTextEdit:focus, QSpinBox:focus {
                border: 1px solid #3b82f6;
            }
            QTabWidget::pane {
                border: 1px solid #334155;
                background-color: #0f172a;
                border-radius: 6px;
            }
            QTabBar::tab {
                background-color: #1e293b;
                color: #94a3b8;
                padding: 10px 20px;
                border: 1px solid #334155;
                border-bottom: none;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                margin-right: 4px;
            }
            QTabBar::tab:selected {
                background-color: #3b82f6;
                color: #ffffff;
                font-weight: bold;
            }
            QTabBar::tab:hover:!selected {
                background-color: #334155;
            }
            QPushButton {
                background-color: #2563eb;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 10px 20px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #3b82f6;
            }
            QPushButton:pressed {
                background-color: #1d4ed8;
            }
            QCheckBox {
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 18px;
                height: 18px;
                border-radius: 4px;
                border: 1px solid #475569;
                background-color: #0b1220;
            }
            QCheckBox::indicator:checked {
                background-color: #3b82f6;
                border: 1px solid #3b82f6;
            }
        """)

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        # Tab 1: Tương Tác
        tab1 = QWidget()
        l1 = QVBoxLayout(tab1)
        l1.setSpacing(15)
        
        group_feed = QGroupBox("Tương tác chung (Newsfeed & Video)")
        g_feed_layout = QVBoxLayout(group_feed)
        self.chk_newsfeed = QCheckBox("Lướt Newsfeed (Tự động cuộn)")
        self.chk_video = QCheckBox("Xem Video / Reels")
        self.chk_like = QCheckBox("Like dạo ngẫu nhiên (Double Tap lên bài)")
        g_feed_layout.addWidget(self.chk_newsfeed)
        g_feed_layout.addWidget(self.chk_video)
        g_feed_layout.addWidget(self.chk_like)
        l1.addWidget(group_feed)

        group_seeding = QGroupBox("Seeding Bài Viết")
        g_seeding_layout = QVBoxLayout(group_seeding)
        self.chk_seeding = QCheckBox("Kích hoạt Seeding (Link -> Comment)")
        self.inp_seed_link = QLineEdit(placeholderText="Link bài viết cần seeding...")
        self.inp_seed_cmt = QTextEdit()
        self.inp_seed_cmt.setPlaceholderText("Nội dung bình luận...")
        self.inp_seed_cmt.setMaximumHeight(55)
        g_seeding_layout.addWidget(self.chk_seeding)
        g_seeding_layout.addWidget(self.inp_seed_link)
        g_seeding_layout.addWidget(self.inp_seed_cmt)
        l1.addWidget(group_seeding)

        group_follow = QGroupBox("Theo dõi / Tham gia")
        g_follow_layout = QFormLayout(group_follow)
        self.chk_follow = QCheckBox("Theo dõi Page")
        self.inp_follow_link = QLineEdit(placeholderText="Link Page...")
        self.chk_join = QCheckBox("Tham gia Nhóm")
        self.inp_join_link = QLineEdit(placeholderText="Link Group...")
        g_follow_layout.addRow(self.chk_follow, self.inp_follow_link)
        g_follow_layout.addRow(self.chk_join, self.inp_join_link)
        l1.addWidget(group_follow)

        l1.addStretch()
        tabs.addTab(tab1, "Tương Tác FB")

        # Tab 2: Nuôi Nick
        tab2 = QWidget()
        l2 = QVBoxLayout(tab2)
        l2.setSpacing(15)
        
        group_friends = QGroupBox("Bạn bè & Story")
        g_friends_layout = QVBoxLayout(group_friends)
        self.chk_add_friend = QCheckBox("Gợi ý kết bạn / Xác nhận lời mời")
        self.chk_story = QCheckBox("Đăng Story / Video Reel")
        g_friends_layout.addWidget(self.chk_add_friend)
        g_friends_layout.addWidget(self.chk_story)
        l2.addWidget(group_friends)

        group_post = QGroupBox("Đăng bài viết mới")
        g_post_layout = QVBoxLayout(group_post)
        self.chk_post = QCheckBox("Kích hoạt đăng Status")
        self.inp_post_text = QTextEdit()
        self.inp_post_text.setPlaceholderText("Nội dung status...")
        self.inp_post_text.setMaximumHeight(70)
        g_post_layout.addWidget(self.chk_post)
        g_post_layout.addWidget(self.inp_post_text)
        l2.addWidget(group_post)

        group_share = QGroupBox("Chia sẻ bài viết")
        g_share_layout = QVBoxLayout(group_share)
        self.chk_share = QCheckBox("Chia sẻ bài viết lên trang cá nhân")
        self.inp_share_link = QLineEdit(placeholderText="Link bài cần chia sẻ...")
        g_share_layout.addWidget(self.chk_share)
        g_share_layout.addWidget(self.inp_share_link)
        l2.addWidget(group_share)

        l2.addStretch()
        tabs.addTab(tab2, "Nuôi Nick FB")

        # Tab 3: Cài đặt nâng cao
        tab3 = QWidget()
        l3 = QVBoxLayout(tab3)
        
        group_timing = QGroupBox("Cài đặt thời gian")
        g_timing_layout = QFormLayout(group_timing)
        self.spin_delay = QSpinBox()
        self.spin_delay.setRange(2, 60)
        self.spin_delay.setValue(5)
        self.spin_duration = QSpinBox()
        self.spin_duration.setRange(10, 7200)
        self.spin_duration.setValue(60)
        
        g_timing_layout.addRow("Thời gian nghỉ mỗi nhịp (giây):", self.spin_delay)
        g_timing_layout.addRow("Thời gian ngâm lướt tối đa (giây):", self.spin_duration)
        l3.addWidget(group_timing)
        l3.addStretch()
        tabs.addTab(tab3, "Cài đặt chung")

        # Nút xác nhận
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btn_box.button(QDialogButtonBox.StandardButton.Ok).setText("Lưu & Chạy")
        btn_box.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        btn_box.accepted.connect(self.accept)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def get_config(self) -> dict:
        return {
            "newsfeed": self.chk_newsfeed.isChecked(),
            "video": self.chk_video.isChecked(),
            "like": self.chk_like.isChecked(),
            "seeding": self.chk_seeding.isChecked(),
            "seed_link": self.inp_seed_link.text().strip(),
            "seed_cmt": self.inp_seed_cmt.toPlainText().strip(),
            "follow": self.chk_follow.isChecked(),
            "follow_link": self.inp_follow_link.text().strip(),
            "join": self.chk_join.isChecked(),
            "join_link": self.inp_join_link.text().strip(),
            "post": self.chk_post.isChecked(),
            "post_text": self.inp_post_text.toPlainText().strip(),
            "delay": self.spin_delay.value(),
            "duration": self.spin_duration.value(),
        }

class MainWindow(QMainWindow):
    status_update_requested = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("ADB Device Manager")
        self.resize(1400, 860)

        self.profile_store = ProfileStore()
        self.devices: list[DeviceInfo] = []
        self.all_devices: list[DeviceInfo] = []
        self._threads: list[TaskThread] = []
        self._selected_serial: str | None = None
        self._screen_slots: dict[str, ScreenSlot] = {}
        self._screen_hwnds: dict[str, int] = {}
        self._screen_pids: dict[str, int] = {}
        self._screen_procs: dict[str, object] = {}
        self._screen_quality: dict[str, str] = {}
        self._embed_retry: dict[str, int] = {}
        self._relaunch_attempts: dict[str, int] = {}
        self._scale_percent = 55
        self._embed_retry_max = 160
        self._duplicate_uid_groups: dict[str, list[str]] = {}

        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(500)
        self._sync_timer.timeout.connect(self._sync_embedded_windows)
        self._sync_timer.start()
        
        self.status_update_requested.connect(self._update_table_status)

        self._build_ui()
        self._apply_style()
        self.refresh_devices()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)

        outer_layout = QVBoxLayout(root)
        outer_layout.setContentsMargins(16, 16, 16, 16)
        outer_layout.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("ADB Device Manager")
        title.setObjectName("titleLabel")
        subtitle = QLabel("Quét thiết bị, chọn nhiều máy, mở scrcpy, cấu hình proxy và Wi-Fi.")
        subtitle.setObjectName("subtitleLabel")
        title_box = QVBoxLayout()
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch(1)

        self.btn_refresh = QPushButton("Quét thiết bị")

        self.btn_select_ops = QPushButton("Quản lý chọn")
        select_menu = QMenu(self)
        self.act_select_current = select_menu.addAction("Chọn máy bôi đen")
        self.act_select_all = select_menu.addAction("Chọn tất cả")
        self.act_clear_selection = select_menu.addAction("Bỏ chọn")
        self.btn_select_ops.setMenu(select_menu)

        self.btn_screen_ops = QPushButton("Quản lý màn hình")
        screen_menu = QMenu(self)
        self.act_open_screen = screen_menu.addAction("Mở màn hình")
        self.act_clear_screens = screen_menu.addAction("Xóa bảng màn hình")
        self.btn_screen_ops.setMenu(screen_menu)

        self.btn_network_ops = QPushButton("Mạng & Proxy")
        network_menu = QMenu(self)
        self.act_wifi_on = network_menu.addAction("Kết nối Wi-Fi (SSID|Pass)")
        self.act_wifi_off = network_menu.addAction("Tắt Wi-Fi")
        self.act_apply_proxy = network_menu.addAction("Áp proxy & Fake (College Proxy)")
        self.act_connect_proxy_app = network_menu.addAction("Kết nối proxy trong app")
        self.act_clear_proxy = network_menu.addAction("Xóa proxy")
        self.btn_network_ops.setMenu(network_menu)

        self.btn_fb_ops = QPushButton("Nghiệp vụ FB")
        fb_menu = QMenu(self)
        self.act_get_fb = fb_menu.addAction("Lấy info FB")
        fb_menu.addSeparator()
        self.act_farm_run = fb_menu.addAction("Chạy kịch bản Tương tác / Nuôi nick")
        self.btn_fb_ops.setMenu(fb_menu)

        self.btn_nav_ops = QPushButton("Điều hướng hàng loạt")
        nav_menu = QMenu(self)
        self.act_open_fb = nav_menu.addAction("1. Mở app Facebook")
        self.act_open_link = nav_menu.addAction("2. Mở Link (Bài viết/Page/Video/Group)")
        self.act_swipe_up = nav_menu.addAction("3. Vuốt lên (Cuộn xuống xem nội dung)")
        self.act_input_text = nav_menu.addAction("4. Nhập chữ (Gõ đoạn comment/bài viết)")
        self.btn_nav_ops.setMenu(nav_menu)

        self.chk_filter_empty_fb = QCheckBox("Lọc máy trống")
        self.chk_filter_empty_fb.stateChanged.connect(self._on_filter_changed)
        self.btn_check_duplicate_uids = QPushButton("Check trùng UID")
        self.btn_check_duplicate_uids.setCursor(Qt.PointingHandCursor)
        self.btn_check_duplicate_uids.clicked.connect(self.check_duplicate_fb_uids)
        self.btn_copy_uids = QPushButton("Copy UID đang hiển thị")
        self.btn_copy_uids.setCursor(Qt.PointingHandCursor)
        self.btn_copy_uids.clicked.connect(self.copy_visible_uids)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        
        for button in (
            self.btn_refresh,
            self.btn_check_duplicate_uids,
            self.btn_copy_uids,
            self.btn_select_ops,
            self.btn_screen_ops,
            self.btn_network_ops,
            self.btn_fb_ops,
            self.btn_nav_ops,
        ):
            button.setCursor(Qt.PointingHandCursor)
            actions.addWidget(button)
            
        actions.addWidget(self.chk_filter_empty_fb)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Tìm: ID, FB, Ghi chú...")
        self.search_input.setFixedWidth(200)
        self.search_input.textChanged.connect(self._on_filter_changed)
        actions.addWidget(self.search_input)

        self.scale_label = QLabel("Kích thước màn: 55%")
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setRange(30, 100)
        self.scale_slider.setValue(self._scale_percent)
        self.scale_slider.setFixedWidth(180)
        actions.addWidget(self.scale_label)
        actions.addWidget(self.scale_slider)
        actions.addStretch(1)

        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            ["", "STT", "ID thiết bị", "Model", "Android", "FB UID", "FB Tên", "Proxy", "Ghi chú", "Trạng thái"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setColumnWidth(0, 42)
        self.table.setColumnWidth(1, 64)
        self.table.setColumnWidth(2, 220)
        self.table.setColumnWidth(3, 180)
        self.table.setColumnWidth(4, 90)
        self.table.setColumnWidth(5, 120)
        self.table.setColumnWidth(6, 160)
        self.table.setColumnWidth(7, 180)
        self.table.setColumnWidth(8, 200)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.currentCellChanged.connect(self._on_current_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

        self.detail_status = QLabel("Chưa chọn thiết bị")
        self.detail_status.setWordWrap(True)
        self.proxy_input = QLineEdit()
        self.proxy_input.setPlaceholderText("host:port hoặc ip:port")
        self.note_input = QLineEdit()
        self.note_input.setPlaceholderText("Ghi chú riêng cho thiết bị")

        self.btn_save_profile = QPushButton("Lưu ghi chú / proxy")
        self.btn_save_profile.setCursor(Qt.PointingHandCursor)

        detail_panel = QWidget()
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(12, 12, 12, 12)
        detail_layout.setSpacing(10)
        detail_title = QLabel("Cấu hình máy đang chọn")
        detail_title.setObjectName("panelTitle")
        detail_layout.addWidget(detail_title)
        detail_layout.addWidget(QLabel("Trạng thái"))
        detail_layout.addWidget(self.detail_status)
        detail_layout.addWidget(QLabel("Proxy"))
        detail_layout.addWidget(self.proxy_input)
        detail_layout.addWidget(QLabel("Ghi chú"))
        detail_layout.addWidget(self.note_input)
        detail_layout.addWidget(self.btn_save_profile)
        detail_layout.addStretch(1)

        splitter = QSplitter()
        splitter.addWidget(self.table)
        splitter.addWidget(detail_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)

        self.screen_wall = QWidget()
        self.screen_grid = QGridLayout(self.screen_wall)
        self.screen_grid.setContentsMargins(8, 8, 8, 8)
        self.screen_grid.setHorizontalSpacing(10)
        self.screen_grid.setVerticalSpacing(10)

        self.screen_scroll = QScrollArea()
        self.screen_scroll.setWidgetResizable(True)
        self.screen_scroll.setWidget(self.screen_wall)

        outer_layout.addLayout(header)
        outer_layout.addLayout(actions)
        outer_layout.addWidget(splitter, 3)
        outer_layout.addWidget(self.screen_scroll, 4)

        self.setStatusBar(QStatusBar())

        self.btn_refresh.clicked.connect(self.refresh_devices)
        self.act_select_current.triggered.connect(self.select_current_row)
        self.act_select_all.triggered.connect(self.select_all_devices)
        self.act_clear_selection.triggered.connect(self.clear_selection)
        self.act_open_screen.triggered.connect(self.open_selected_screens)
        self.act_clear_screens.triggered.connect(self.clear_screen_wall)
        self.act_wifi_on.triggered.connect(partial(self.set_wifi_for_selected, True))
        self.act_wifi_off.triggered.connect(partial(self.set_wifi_for_selected, False))
        self.act_apply_proxy.triggered.connect(self.apply_proxy_to_selected)
        self.act_connect_proxy_app.triggered.connect(self.connect_proxy_in_app_for_selected)
        self.act_clear_proxy.triggered.connect(self.clear_proxy_for_selected)
        self.btn_save_profile.clicked.connect(self.save_current_profile)
        self.act_get_fb.triggered.connect(self.get_fb_info_for_selected)
        self.act_farm_run.triggered.connect(self.open_farm_dialog)
        self.act_open_fb.triggered.connect(self.nav_open_fb)
        self.act_open_link.triggered.connect(self.nav_open_link)
        self.act_swipe_up.triggered.connect(self.nav_swipe_up)
        self.act_input_text.triggered.connect(self.nav_input_text)
        self.scale_slider.valueChanged.connect(self._on_scale_changed)

        self._update_action_state(False)

    def _apply_style(self) -> None:
        app_font = QFont("Segoe UI", 10)
        self.setFont(app_font)
        self.setStyleSheet(
            """
            QMainWindow, QDialog, QMessageBox { background: #0f172a; }
            QWidget { color: #e5e7eb; }
            QLabel#titleLabel { font-size: 28px; font-weight: 700; color: #f8fafc; }
            QLabel#subtitleLabel { color: #94a3b8; }
            QLabel#panelTitle { font-size: 16px; font-weight: 600; color: #f8fafc; }
            QPushButton {
                background-color: #2563eb;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 10px 14px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: #3b82f6; }
            QPushButton:pressed { background-color: #1d4ed8; }
            QPushButton:disabled { color: #64748b; background-color: #1e293b; }
            QMenu {
                background-color: #1e293b;
                color: #f8fafc;
                border: 1px solid #334155;
            }
            QMenu::item:selected {
                background-color: #3b82f6;
            }
            QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox {
                background-color: #0b1220;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 8px;
            }
            QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus {
                border: 1px solid #3b82f6;
            }
            QTableWidget {
                background: #0b1220;
                gridline-color: #1f2937;
                alternate-background-color: #0f172a;
                selection-background-color: #2563eb;
                selection-color: #ffffff;
                border: 1px solid #1f2937;
                border-radius: 12px;
            }
            QHeaderView::section {
                background: #111827;
                color: #cbd5e1;
                padding: 10px;
                border: none;
                border-bottom: 1px solid #1f2937;
            }
            QSplitter::handle { background: #1f2937; }
            QScrollArea {
                background: #0b1220;
                border: 1px solid #1f2937;
                border-radius: 12px;
            }
            QFrame#screenCard {
                background: #0f172a;
                border: 1px solid #334155;
                border-radius: 10px;
            }
            QFrame#screenHost {
                background: #020617;
                border: 1px solid #1f2937;
                border-radius: 8px;
            }
            QLabel#slotStatus {
                color: #93c5fd;
                font-size: 11px;
            }
            """
        )

    def _set_busy(self, busy: bool, message: str = "") -> None:
        for button in (
            self.btn_refresh,
            self.btn_select_ops,
            self.btn_screen_ops,
            self.btn_network_ops,
            self.btn_fb_ops,
            self.btn_nav_ops,
            self.btn_save_profile,
        ):
            button.setDisabled(busy)
            
        if message:
            self.statusBar().showMessage(message)

    def _update_action_state(self, has_selection: bool) -> None:
        self.act_select_current.setEnabled(self.table.currentRow() >= 0)
        self.act_open_screen.setEnabled(has_selection)
        self.act_wifi_on.setEnabled(has_selection)
        self.act_wifi_off.setEnabled(has_selection)
        self.act_apply_proxy.setEnabled(has_selection)
        self.act_connect_proxy_app.setEnabled(has_selection)
        self.act_clear_proxy.setEnabled(has_selection)
        self.act_get_fb.setEnabled(has_selection)
        self.act_farm_run.setEnabled(has_selection)
        self.act_open_fb.setEnabled(has_selection)
        self.act_open_link.setEnabled(has_selection)
        self.act_swipe_up.setEnabled(has_selection)
        self.act_input_text.setEnabled(has_selection)
        self.btn_save_profile.setEnabled(has_selection)

    def _start_task(self, func, success_callback=None, busy_message: str = "Đang xử lý...") -> None:
        self._set_busy(True, busy_message)
        thread = TaskThread(func)
        thread.succeeded.connect(lambda result: self._finish_task(result, success_callback))
        thread.failed.connect(self._task_failed)
        thread.finished.connect(lambda: self._cleanup_thread(thread))
        self._threads.append(thread)
        thread.start()

    def _cleanup_thread(self, thread: TaskThread) -> None:
        if thread in self._threads:
            self._threads.remove(thread)

    def _finish_task(self, result, success_callback) -> None:
        self._set_busy(False)
        if success_callback:
            success_callback(result)

    def _update_table_status(self, serial: str, status: str) -> None:
        device = self._device_by_serial(serial)
        if device:
            device.state = status
        
        # Tìm dòng và cập nhật text
        for row in range(self.table.rowCount()):
            if self._serial_at_row(row) == serial:
                item = self.table.item(row, 9)
                if item:
                    item.setText(status)
                break

    def _task_failed(self, message: str) -> None:
        self._set_busy(False)
        QMessageBox.critical(self, "Lỗi", message)
        self.statusBar().showMessage(message, 7000)

    def refresh_devices(self) -> None:
        def work() -> list[DeviceInfo]:
            devices = list_devices()
            for device in devices:
                profile = self.profile_store.get(device.serial)
                device.proxy = profile.proxy
                device.note = profile.note
                device.fb_uid = profile.fb_uid
                device.fb_name = profile.fb_name
            return devices

        self._start_task(work, self._populate_table, "Đang quét thiết bị ADB...")

    def _populate_table(self, devices: list[DeviceInfo]) -> None:
        self.all_devices = devices
        self._render_table()
        
    def _on_filter_changed(self) -> None:
        self._render_table()

    def _render_table(self) -> None:
        raw_devices = self.all_devices

        # 1. Filter máy trống
        if self.chk_filter_empty_fb.isChecked():
            def is_empty(val: str | None) -> bool:
                if not val:
                    return True
                return val.strip().lower() in ("", "trống", "none", "null")
            raw_devices = [d for d in raw_devices if is_empty(d.fb_uid) or is_empty(d.fb_name)]

        # 2. Filter theo Search Input
        q = self.search_input.text().strip().lower()
        if q:
            filtered = []
            for d in raw_devices:
                match = (
                    (q in d.serial.lower()) or 
                    (d.fb_uid and q in d.fb_uid.lower()) or 
                    (d.fb_name and q in d.fb_name.lower()) or 
                    (d.note and q in d.note.lower())
                )
                if match:
                    filtered.append(d)
            raw_devices = filtered

        self.devices = list(raw_devices)

        self.table.setRowCount(0)

        for index, device in enumerate(self.devices, start=1):
            row = self.table.rowCount()
            self.table.insertRow(row)

            checkbox_item = QTableWidgetItem()
            checkbox_item.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            )
            checkbox_item.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, checkbox_item)

            values = [
                str(index),
                device.serial,
                device.display_name,
                device.android_version or "",
                device.fb_uid or "",
                device.fb_name or "",
                device.proxy or "",
                device.note or "",
                device.state,
            ]
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value)
                item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(row, column, item)

        self._apply_duplicate_uid_highlight()

        self.statusBar().showMessage(f"Đã quét {len(self.all_devices)} thiết bị. (Đang hiển thị {len(self.devices)})", 5000)
        self.btn_copy_uids.setEnabled(any((device.fb_uid or "").strip() for device in self.devices))
        self.btn_check_duplicate_uids.setEnabled(any((device.fb_uid or "").strip() for device in self.devices))
        self._update_detail_panel()
        self._update_action_state(bool(self.selected_serials()))

    def _apply_duplicate_uid_highlight(self) -> None:
        if not self._duplicate_uid_groups:
            return

        highlight_bg = QBrush(QColor("#7c2d12"))
        highlight_fg = QBrush(QColor("#fff7ed"))
        bold_font = QFont(self.font())
        bold_font.setBold(True)

        uid_to_rows: dict[str, list[int]] = {}
        for row, device in enumerate(self.devices):
            uid = (device.fb_uid or "").strip()
            if uid in self._duplicate_uid_groups:
                uid_to_rows.setdefault(uid, []).append(row)

        for uid, rows in uid_to_rows.items():
            if len(rows) < 2:
                continue
            serials = self._duplicate_uid_groups.get(uid, [])
            stt_values = [str(row + 1) for row in rows]
            tooltip = f"Trùng UID: {uid}\nSTT: {', '.join(stt_values)}\nMáy: {', '.join(serials)}"
            for row in rows:
                for column in range(self.table.columnCount()):
                    item = self.table.item(row, column)
                    if not item:
                        continue
                    item.setBackground(highlight_bg)
                    item.setForeground(highlight_fg)
                    item.setFont(bold_font)
                    item.setToolTip(tooltip)
                status_item = self.table.item(row, 9)
                if status_item:
                    status_item.setText(f"Trùng UID x{len(rows)}")

    def check_duplicate_fb_uids(self) -> None:
        groups: dict[str, list[str]] = {}
        for device in self.devices:
            uid = (device.fb_uid or "").strip()
            if not uid:
                continue
            groups.setdefault(uid, []).append(device.serial)

        self._duplicate_uid_groups = {uid: serials for uid, serials in groups.items() if len(serials) > 1}
        if not self._duplicate_uid_groups:
            self._render_table()
            self.statusBar().showMessage("Không tìm thấy UID nào bị trùng.", 5000)
            QMessageBox.information(self, "Check trùng UID", "Không tìm thấy máy nào trùng tài khoản Facebook theo UID.")
            return

        self._render_table()
        self.statusBar().showMessage(f"Phát hiện {len(self._duplicate_uid_groups)} UID bị trùng.", 7000)

    def copy_visible_uids(self) -> None:
        uids: list[str] = []
        seen: set[str] = set()
        for device in self.devices:
            uid = (device.fb_uid or "").strip()
            if not uid:
                continue
            if uid in seen:
                continue
            seen.add(uid)
            uids.append(uid)

        if not uids:
            self.statusBar().showMessage("Không có UID nào để copy.", 4000)
            QMessageBox.information(self, "Copy UID", "Không có UID nào trong danh sách đang hiển thị.")
            return

        QApplication.clipboard().setText("\n".join(uids))
        self.statusBar().showMessage(f"Đã copy {len(uids)} UID.", 4000)

    def _on_cell_clicked(self, row: int, column: int) -> None:
        if column == 0:
            item = self.table.item(row, 0)
            if item is not None:
                item.setCheckState(
                    Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked
                )
        self._update_detail_panel()
        self._update_action_state(bool(self.selected_serials()))

    def _on_selection_changed(self) -> None:
        self._selected_serial = self._primary_selected_serial()
        self._update_detail_panel()
        self._update_action_state(bool(self.selected_serials()))

    def _on_current_changed(self, current_row: int, _current_column: int, _previous_row: int, _previous_column: int) -> None:
        self._selected_serial = self._serial_at_row(current_row)
        self.act_select_current.setEnabled(current_row >= 0)
        self._update_detail_panel()

    def _serial_at_row(self, row: int) -> str | None:
        if row < 0:
            return None
        item = self.table.item(row, 2)
        return item.text() if item else None

    def _selected_rows(self) -> list[int]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return rows

    def _primary_selected_serial(self) -> str | None:
        rows = self._selected_rows()
        if rows:
            return self._serial_at_row(rows[0])
        if self.table.currentRow() >= 0:
            return self._serial_at_row(self.table.currentRow())
        return None

    def selected_serials(self) -> list[str]:
        selected_rows = self._selected_rows()
        rows = selected_rows if selected_rows else []
        serials: list[str] = []

        if rows:
            for row in rows:
                serial = self._serial_at_row(row)
                if serial:
                    serials.append(serial)
            return serials

        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                serial = self._serial_at_row(row)
                if serial:
                    serials.append(serial)
        return serials

    def _device_by_serial(self, serial: str) -> DeviceInfo | None:
        for device in self.all_devices:
            if device.serial == serial:
                return device
        return None

    def _current_device(self) -> DeviceInfo | None:
        if not self._selected_serial:
            return None
        return self._device_by_serial(self._selected_serial)

    def _update_detail_panel(self) -> None:
        device = self._current_device()
        if not device:
            self.detail_status.setText("Chưa chọn thiết bị")
            self.proxy_input.clear()
            self.note_input.clear()
            return

        self.detail_status.setText(
            f"Serial: {device.serial}\nModel: {device.display_name}\nAndroid: {device.android_version or 'Không rõ'}\nTrạng thái: {device.state}"
        )
        self.proxy_input.setText(device.proxy)
        self.note_input.setText(device.note)

    def select_current_row(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        self.table.selectRow(row)
        item = self.table.item(row, 0)
        if item is not None:
            item.setCheckState(Qt.CheckState.Checked)
        self._update_action_state(bool(self.selected_serials()))

    def select_all_devices(self) -> None:
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            index = self.table.model().index(row, 0)
            self.table.selectionModel().select(
                index,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
            item = self.table.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Checked)
        self._update_action_state(bool(self.selected_serials()))

    def clear_selection(self) -> None:
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.CheckState.Unchecked)
        self._selected_serial = None
        self._update_detail_panel()
        self._update_action_state(False)

    def _require_selection(self) -> list[str]:
        serials = self.selected_serials()
        if not serials:
            QMessageBox.information(self, "Thông báo", "Hãy bôi đen hoặc tick ít nhất một thiết bị.")
        return serials

    def open_selected_screens(self) -> None:
        serials = self._require_selection()
        if not serials:
            return

        ready_serials: list[str] = []
        skipped_serials: list[str] = []
        for serial in serials:
            device = self._device_by_serial(serial)
            if device and device.state == "device":
                ready_serials.append(serial)
            else:
                skipped_serials.append(serial)

        if skipped_serials:
            self.statusBar().showMessage(
                f"Bỏ qua {len(skipped_serials)} thiết bị chưa sẵn sàng: {', '.join(skipped_serials)}",
                7000,
            )

        if not ready_serials:
            QMessageBox.information(self, "Thông báo", "Không có thiết bị nào ở trạng thái device để mở màn hình.")
            return

        already_open = [s for s in ready_serials if s in self._screen_procs]
        ready_serials = [s for s in ready_serials if s not in self._screen_procs]

        if already_open:
            self.statusBar().showMessage(
                f"Đang mở sẵn {len(already_open)} máy, bỏ qua: {', '.join(already_open)}",
                6000,
            )

        if not ready_serials:
            return

        quality = "low" if len(ready_serials) >= 12 else "balanced"

        def work() -> list[tuple[str, object, int, int, int, str]]:
            launched: list[tuple[str, object, int, int, int, str]] = []
            for serial in ready_serials:
                proc, win_w, win_h = launch_scrcpy(serial, quality=quality)
                launched.append((serial, proc, proc.pid if proc else 0, win_w, win_h, quality))
                # Stagger process start to avoid flooding ADB/scrcpy when opening many devices.
                time.sleep(0.45 if quality == "low" else 0.25)
            return launched

        self._start_task(work, self._on_screens_opened, busy_message="Đang mở màn hình thiết bị...")

    def _create_screen_slot(self, serial: str, base_w: int, base_h: int) -> ScreenSlot:
        root = QFrame()
        root.setObjectName("screenCard")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel(serial)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        refresh_btn = QPushButton("R")
        refresh_btn.setFixedSize(26, 24)
        refresh_btn.setCursor(Qt.PointingHandCursor)
        refresh_btn.setToolTip("Mở lại máy này")
        refresh_btn.clicked.connect(lambda: self._relaunch_screen(serial, force=True))

        close_btn = QPushButton("X")
        close_btn.setFixedSize(26, 24)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(lambda: self.close_screen_slot(serial))

        header.addWidget(title, 1)
        header.addWidget(refresh_btn, 0)
        header.addWidget(close_btn, 0)

        status = QLabel("Connecting")
        status.setObjectName("slotStatus")
        status.setAlignment(Qt.AlignmentFlag.AlignCenter)

        host = QFrame()
        host.setObjectName("screenHost")

        layout.addLayout(header)
        layout.addWidget(status)
        layout.addWidget(host)

        slot = ScreenSlot(
            serial=serial,
            root=root,
            host=host,
            title=title,
            status=status,
            refresh_btn=refresh_btn,
            close_btn=close_btn,
            base_w=base_w,
            base_h=base_h,
        )
        self._screen_slots[serial] = slot
        return slot

    def _set_slot_status(self, serial: str, text: str) -> None:
        slot = self._screen_slots.get(serial)
        if slot:
            slot.status.setText(text)

    def _on_screens_opened(self, launched: list[tuple[str, object, int, int, int, str]]) -> None:
        if not launched:
            return

        for serial, proc, pid, base_w, base_h, quality in launched:
            if serial not in self._screen_slots:
                slot = self._create_screen_slot(serial, base_w or 540, base_h or 960)
                self.screen_grid.addWidget(slot.root)
            else:
                slot = self._screen_slots[serial]
                if base_w > 0 and base_h > 0:
                    slot.base_w = base_w
                    slot.base_h = base_h

            if pid:
                self._screen_pids[serial] = pid
            if proc is not None:
                self._screen_procs[serial] = proc
                self._screen_quality[serial] = quality
            self._embed_retry[serial] = 0
            self._relaunch_attempts.setdefault(serial, 0)
            self._set_slot_status(serial, "Connecting")
            QTimer.singleShot(400, lambda s=serial: self._try_embed_screen(s))

        self._reflow_screen_grid()
        self._sync_embedded_windows()

    def _kill_screen_process(self, serial: str) -> None:
        proc = self._screen_procs.pop(serial, None)
        self._screen_quality.pop(serial, None)
        if proc is not None:
            try:
                poll = proc.poll() if hasattr(proc, "poll") else None
                if poll is None and hasattr(proc, "terminate"):
                    proc.terminate()
            except Exception:
                pass

        pid = self._screen_pids.pop(serial, 0)
        if pid and os.name == "nt":
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
            except Exception:
                pass

    def close_screen_slot(self, serial: str) -> None:
        slot = self._screen_slots.pop(serial, None)
        self._screen_hwnds.pop(serial, None)
        self._embed_retry.pop(serial, None)
        self._relaunch_attempts.pop(serial, None)
        self._kill_screen_process(serial)
        if slot:
            slot.root.deleteLater()
        self._reflow_screen_grid()

    def _relaunch_screen(self, serial: str, force: bool = False) -> None:
        slot = self._screen_slots.get(serial)
        if not slot:
            return

        attempts = self._relaunch_attempts.get(serial, 0)
        if attempts >= 2 and not force:
            self._set_slot_status(serial, "Failed")
            return

        self._relaunch_attempts[serial] = 0 if force else attempts + 1
        shown_attempt = (attempts + 1) if not force else 1
        self._set_slot_status(serial, "Retrying")
        self.statusBar().showMessage(
            f"Đang thử mở lại máy {serial} (lần {shown_attempt})...",
            5000,
        )

        self._screen_hwnds.pop(serial, None)
        self._embed_retry[serial] = 0
        self._kill_screen_process(serial)

        quality = self._screen_quality.get(serial, "low")

        def _start() -> None:
            try:
                proc, win_w, win_h = launch_scrcpy(serial, quality=quality)
                if proc is not None:
                    self._screen_procs[serial] = proc
                    self._screen_pids[serial] = proc.pid
                    self._screen_quality[serial] = quality
                if win_w > 0 and win_h > 0:
                    slot.base_w = win_w
                    slot.base_h = win_h
                self._set_slot_status(serial, "Connecting")
                QTimer.singleShot(500, lambda s=serial: self._try_embed_screen(s))
            except Exception as exc:  # noqa: BLE001
                self._set_slot_status(serial, "Failed")
                self.statusBar().showMessage(f"Mở lại {serial} thất bại: {exc}", 7000)

        QTimer.singleShot(650, _start)

    def _scale_size(self, base_w: int, base_h: int) -> tuple[int, int]:
        scale = self._scale_percent / 100.0
        w = max(180, int(base_w * scale))
        h = max(320, int(base_h * scale))
        return w, h

    def _reflow_screen_grid(self) -> None:
        slots = list(self._screen_slots.values())
        if not slots:
            return

        for i in reversed(range(self.screen_grid.count())):
            item = self.screen_grid.itemAt(i)
            widget = item.widget() if item else None
            if widget:
                self.screen_grid.removeWidget(widget)

        sample_w, _ = self._scale_size(slots[0].base_w, slots[0].base_h)
        available = max(300, self.screen_scroll.viewport().width() - 24)
        cols = max(1, available // max(220, sample_w + 20))

        for index, slot in enumerate(slots):
            w, h = self._scale_size(slot.base_w, slot.base_h)
            slot.host.setMinimumSize(w, h)
            slot.host.setMaximumSize(w, h)
            slot.root.setMinimumSize(w + 18, h + 62)
            slot.root.setMaximumSize(w + 18, h + 62)
            row = index // cols
            col = index % cols
            self.screen_grid.addWidget(slot.root, row, col)

        self._sync_embedded_windows()

    def _try_embed_screen(self, serial: str) -> None:
        slot = self._screen_slots.get(serial)
        if not slot:
            return
        if serial in self._screen_hwnds:
            return
        pid = self._screen_pids.get(serial, 0)
        hwnd = _find_scrcpy_window(serial, pid)
        if hwnd is None:
            retries = self._embed_retry.get(serial, 0)
            proc = self._screen_procs.get(serial)
            if proc is not None and hasattr(proc, "poll") and proc.poll() is not None:
                # Process already exited, stop retrying for this serial.
                self._set_slot_status(serial, "Exited")
                return

            if retries < self._embed_retry_max:
                self._embed_retry[serial] = retries + 1
                QTimer.singleShot(250, lambda s=serial: self._try_embed_screen(s))
            elif retries == self._embed_retry_max:
                self.statusBar().showMessage(
                    f"Máy {serial} đang chậm lên hình, tiếp tục thử nhúng...",
                    5000,
                )
                self._set_slot_status(serial, "Waiting embed")
                self._embed_retry[serial] = retries + 1
                QTimer.singleShot(700, lambda s=serial: self._try_embed_screen(s))
            else:
                # Keep trying slowly for delayed windows.
                if retries == self._embed_retry_max + 20:
                    self._relaunch_screen(serial)
                QTimer.singleShot(1000, lambda s=serial: self._try_embed_screen(s))
            return

        self._screen_hwnds[serial] = hwnd
        _reparent_window(hwnd, int(slot.host.winId()))
        _move_window(hwnd, slot.host.width(), slot.host.height())
        self._set_slot_status(serial, "Running")

    def _sync_embedded_windows(self) -> None:
        # Maintain existing embedded windows.
        for serial, hwnd in list(self._screen_hwnds.items()):
            slot = self._screen_slots.get(serial)
            if not slot:
                continue
            _move_window(hwnd, slot.host.width(), slot.host.height())

        # For any slot not embedded yet, trigger another attach attempt.
        for serial in list(self._screen_slots.keys()):
            if serial not in self._screen_hwnds:
                self._try_embed_screen(serial)

    def _on_scale_changed(self, value: int) -> None:
        self._scale_percent = value
        self.scale_label.setText(f"Kích thước màn: {value}%")
        self._reflow_screen_grid()

    def clear_screen_wall(self) -> None:
        for serial in list(self._screen_slots.keys()):
            self.close_screen_slot(serial)

    def set_wifi_for_selected(self, enabled: bool) -> None:
        if not enabled:
            serials = self._require_selection()
            if not serials: return
            def work() -> None:
                for serial in serials:
                    set_wifi(serial, False)
                    self.status_update_requested.emit(serial, "Đã tắt Wi-Fi")
            self._start_task(work, busy_message="Đang tắt Wi-Fi cho thiết bị...")
            return

        serials = self._require_selection()
        if not serials:
            return
            
        text, ok = QInputDialog.getText(
            self,
            "Kết nối Wi-Fi",
            "Nhập Wi-Fi theo định dạng: Tên_Wifi|Mật_khẩu",
        )
        if not ok or not text.strip(): return
        
        parts = text.strip().split("|")
        if len(parts) != 2:
            QMessageBox.critical(self, "Lỗi", "Sai định dạng. Vui lòng nhập: Tên_Wifi|Mật_khẩu")
            return
            
        ssid, password = parts[0].strip(), parts[1].strip()

        def work() -> None:
            import concurrent.futures
            
            def process_wifi(serial: str) -> None:
                self.status_update_requested.emit(serial, f"Đang kết nối: {ssid}")
                ok_connect = connect_wifi(serial, ssid, password)
                if ok_connect:
                    self.status_update_requested.emit(serial, f"Wi-Fi OK")
                else:
                    self.status_update_requested.emit(serial, f"Lỗi Wi-Fi")
                    
            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
                for _ in executor.map(process_wifi, serials):
                    pass

        self._start_task(work, busy_message="Đang kiểm tra và kết nối Wi-Fi hàng loạt...")

    def _proxy_value(self) -> str:
        proxy = self.proxy_input.text().strip()
        if not proxy:
            raise AdbError("Proxy trống.")
        return proxy

    def apply_proxy_to_selected(self) -> None:
        serials = self._require_selection()
        if not serials:
            return

        text, ok = QInputDialog.getMultiLineText(
            self,
            "Gán Proxy Hàng Loạt",
            f"Nhập danh sách proxy (mỗi dòng 1 proxy). Đã chọn {len(serials)} máy:\nVD: ip:port hoặc ip:port:user:pass",
        )
        if not ok or not text.strip():
            return

        proxies = [p.strip() for p in text.strip().split("\n") if p.strip()]
        if not proxies:
            return

        def work() -> None:
            import concurrent.futures
            
            def process_proxy(index_serial_tuple: tuple[int, str]) -> None:
                index, serial = index_serial_tuple
                proxy = proxies[index % len(proxies)]
                
                self.status_update_requested.emit(serial, "Đang gán Proxy...")
                set_proxy(serial, proxy)
                self.profile_store.update(serial, proxy=proxy)
                
                self.status_update_requested.emit(serial, "Khởi động Fake IP...")
                ok_proxy = connect_college_proxy(serial)
                if ok_proxy:
                    self.status_update_requested.emit(serial, "Proxy + Fake OK")
                else:
                    self.status_update_requested.emit(serial, "Lỗi Fake Proxy")
                    
            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
                list(executor.map(process_proxy, enumerate(serials)))

        def on_success(_: object = None) -> None:
            self.refresh_devices()
            self.statusBar().showMessage("Đã áp dụng proxy xong.", 5000)

        self._start_task(work, on_success, busy_message="Đang áp proxy cho thiết bị...")

    def connect_proxy_in_app_for_selected(self) -> None:
        serials = self._require_selection()
        if not serials:
            return

        def work() -> None:
            for index, serial in enumerate(serials, start=1):
                profile = self.profile_store.get(serial)
                device = self._device_by_serial(serial)
                proxy = profile.proxy.strip() or (device.proxy if device and device.proxy else "").strip()
                if not proxy:
                    self.status_update_requested.emit(serial, "Thiếu proxy trong dữ liệu máy")
                    continue

                self.status_update_requested.emit(serial, f"[{index}/{len(serials)}] Bắt đầu kết nối proxy...")
                ok_proxy = connect_college_proxy(
                    serial,
                    proxy=proxy,
                    progress=lambda message, s=serial: self.status_update_requested.emit(s, message),
                )
                if ok_proxy:
                    self.status_update_requested.emit(serial, "Proxy đã kết nối OK")
                else:
                    self.status_update_requested.emit(serial, "Kết nối proxy thất bại")

        def on_success(_: object = None) -> None:
            self.refresh_devices()
            self.statusBar().showMessage("Đã chạy xong kết nối proxy trong app.", 5000)

        self._start_task(work, on_success, busy_message="Đang kết nối proxy trong app cho thiết bị...")

    def clear_proxy_for_selected(self) -> None:
        serials = self._require_selection()
        if not serials:
            return

        def work() -> None:
            for serial in serials:
                clear_proxy(serial)
                self.profile_store.update(serial, proxy="")

        self._start_task(work, busy_message="Đang xóa proxy khỏi thiết bị...")

    def save_current_profile(self) -> None:
        device = self._current_device()
        if not device:
            QMessageBox.information(self, "Thông báo", "Hãy chọn một thiết bị để lưu cấu hình.")
            return

        proxy = self.proxy_input.text().strip()
        note = self.note_input.text().strip()

        def work() -> None:
            self.profile_store.update(device.serial, proxy=proxy, note=note)

        self._start_task(work, busy_message="Đang lưu cấu hình thiết bị...")

    def get_fb_info_for_selected(self) -> None:
        serials = self._require_selection()
        if not serials:
            return

        def work() -> dict[str, tuple[str, str]]:
            import concurrent.futures

            results = {}

            def fetch_info(serial: str) -> tuple[str, str, str]:
                self.status_update_requested.emit(serial, "Đang lấy info...")
                uid, name = get_fb_info(serial)
                return serial, uid, name

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(serials), 20)) as executor:
                # Dùng map để xử lý song song
                for serial, uid, name in executor.map(fetch_info, serials):
                    results[serial] = (uid, name)

            return results

        def on_success(results: dict[str, tuple[str, str]]) -> None:
            for serial, (uid, name) in results.items():
                device = self._device_by_serial(serial)
                if device:
                    device.fb_uid = uid
                    device.fb_name = name
                self.profile_store.update(serial, fb_uid=uid, fb_name=name)
            
            self._render_table()
            self.statusBar().showMessage("Đã lấy xong thông tin Facebook.", 5000)

        self._start_task(work, on_success, busy_message="Đang cào thông tin FB, vui lòng chờ (có thể mất một lúc)...")

    def open_farm_dialog(self) -> None:
        serials = self._require_selection()
        if not serials: return

        dialog = FarmConfigDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            config = dialog.get_config()
            self._start_farm_task(serials, config)

    def _start_farm_task(self, serials: list[str], config: dict) -> None:
        def work():
            import concurrent.futures

            def process_farm(serial: str) -> None:
                delay = config["delay"]
                duration = config["duration"]
                
                self.status_update_requested.emit(serial, "Đang mở Facebook...")
                open_facebook(serial)
                time.sleep(6)
                
                start_time = time.time()
                
                # Kịch bản 1 lần (Seeding, Follow, Tham gia Group, Đăng bài)
                if config["seeding"] and config["seed_link"]:
                    self.status_update_requested.emit(serial, "Đang Seeding...")
                    open_link(serial, config["seed_link"])
                    time.sleep(6)
                    swipe(serial, "up")
                    time.sleep(2)
                    if config["seed_cmt"]:
                        input_text(serial, config["seed_cmt"])
                        time.sleep(1.5)
                        keyevent(serial, 66) # Nhấn Enter
                    time.sleep(delay)

                if config["follow"] and config["follow_link"]:
                    self.status_update_requested.emit(serial, "Đang Mở Page...")
                    try:
                        ok = follow_facebook_page(serial, config["follow_link"])
                        self.status_update_requested.emit(serial, "Đã theo dõi" if ok else "Không theo dõi được")
                    except Exception as exc:
                        self.status_update_requested.emit(serial, f"Lỗi theo dõi: {exc}")
                    time.sleep(delay)

                if config["join"] and config["join_link"]:
                    self.status_update_requested.emit(serial, "Đang mở Group...")
                    try:
                        ok = join_facebook_group(serial, config["join_link"])
                        self.status_update_requested.emit(serial, "Đã tham gia" if ok else "Không tham gia được")
                    except Exception as exc:
                        self.status_update_requested.emit(serial, f"Lỗi tham gia: {exc}")
                    time.sleep(delay)

                # Kịch bản ngâm (Newsfeed, Reels)
                while time.time() - start_time < duration:
                    if config["newsfeed"]:
                        self.status_update_requested.emit(serial, "Đang lướt feed...")
                        swipe(serial, "up")
                        time.sleep(2)
                        
                        if config["like"] and random.random() < 0.4:
                            self.status_update_requested.emit(serial, "Thả Like dạo...")
                            tap(serial, 540, 800)
                            time.sleep(0.1)
                            tap(serial, 540, 800) # Double tap thả tim
                        
                    time.sleep(delay)
                    
                self.status_update_requested.emit(serial, "Đã chạy xong kịch bản")

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(serials), 20)) as executor:
                list(executor.map(process_farm, serials))

        self._start_task(work, busy_message="Đang thực thi bộ máy Nuôi nick tự động hàng loạt...")

    def _prompt_delay(self) -> tuple[float, float] | None:
        text, ok = QInputDialog.getText(
            self, "Khoảng nghỉ ngẫu nhiên", "Nhập thời gian chờ ngẫu nhiên giữa mỗi máy và mỗi tác vụ (ví dụ: 1-3 giây):",
            text="1-3"
        )
        if not ok or not text.strip(): return None
        try:
            parts = text.split("-")
            min_val = float(parts[0])
            max_val = float(parts[1]) if len(parts) > 1 else min_val
            return min(min_val, max_val), max(min_val, max_val)
        except Exception:
            QMessageBox.warning(self, "Lỗi", "Vui lòng nhập định dạng số, ví dụ 1-3")
            return None

    def nav_open_fb(self) -> None:
        serials = self._require_selection()
        if not serials: return
        delay_range = self._prompt_delay()
        if not delay_range: return

        def work():
            for serial in serials:
                self.status_update_requested.emit(serial, "Mở Facebook...")
                open_facebook(serial)
                time.sleep(random.uniform(delay_range[0], delay_range[1]))
                self.status_update_requested.emit(serial, "")

        self._start_task(work, busy_message="Đang mở app Facebook đồng loạt...")

    def nav_open_link(self) -> None:
        serials = self._require_selection()
        if not serials: return
        
        url, ok = QInputDialog.getText(self, "Mở Link Facebook", "Dán Link Bài viết, Group, Page hoặc Video Reels cần tương tác/seeding:")
        if not ok or not url.strip(): return
        
        delay_range = self._prompt_delay()
        if not delay_range: return

        def work():
            for serial in serials:
                self.status_update_requested.emit(serial, "Mở Link...")
                open_link(serial, url.strip())
                time.sleep(random.uniform(delay_range[0], delay_range[1]))
                self.status_update_requested.emit(serial, "")

        self._start_task(work, busy_message="Đang bung Link đồng loạt...")

    def nav_swipe_up(self) -> None:
        serials = self._require_selection()
        if not serials: return
        delay_range = self._prompt_delay()
        if not delay_range: return

        def work():
            for serial in serials:
                self.status_update_requested.emit(serial, "Đang lướt feed...")
                swipe(serial, "up")
                time.sleep(random.uniform(delay_range[0], delay_range[1]))
                self.status_update_requested.emit(serial, "")

        self._start_task(work, busy_message="Đơn lệnh vuốt cuộn màn hình trên máy...")

    def nav_input_text(self) -> None:
        serials = self._require_selection()
        if not serials: return
        
        text, ok = QInputDialog.getMultiLineText(self, "Gõ nội dung (Comment/Seeding/Đăng bài)", "Dán văn bản cần gõ:\n(Bạn cần chạm trỏ chuột vào đúng ô nhập trên màn hình điều khiển trước khi thao tác này chạy)")
        if not ok or not text.strip(): return
        
        delay_range = self._prompt_delay()
        if not delay_range: return

        def work():
            for serial in serials:
                self.status_update_requested.emit(serial, "Đang gõ chữ...")
                input_text(serial, text.strip())
                time.sleep(random.uniform(delay_range[0], delay_range[1]))
                self.status_update_requested.emit(serial, "")

        self._start_task(work, busy_message="Đang đẩy chữ vào bàn phím ảo đồng loạt...")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(0, self._reflow_screen_grid)


def run_app() -> None:
    app = QApplication([])
    window = MainWindow()
    window.show()
    app.exec()
