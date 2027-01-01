from pathlib import Path

CHECK = (Path(__file__).parent / "check.svg").as_posix()

QSS = """
* { font-family: 'Segoe UI'; font-size: 10pt; color: #1d2b2a; }
QMainWindow, #page { background: #f4f7f6; }
#sidebar { background: #12312e; }
#brand { color: #ffffff; font-size: 17pt; font-weight: 600; padding: 22px 20px 18px 20px; }
#sidebar QPushButton { color: #b9cfcb; background: transparent; border: none; text-align: left;
    padding: 11px 20px; border-left: 3px solid transparent; }
#sidebar QPushButton:hover { background: #1a413d; color: #ffffff; }
#sidebar QPushButton:checked { background: #1f4d48; color: #ffffff; border-left-color: #4fd1b5; }
#sidebar QPushButton:focus { color: #ffffff; }
#adminNote { color: #b9cfcb; padding: 8px 20px; font-size: 9pt; }
#title { font-size: 18pt; font-weight: 600; }
#muted { color: #5b6b69; }
#total { font-size: 26pt; font-weight: 600; color: #0b7a68; }
#card { background: #ffffff; border: 1px solid #dde6e4; border-radius: 8px; }
#card[drive="true"]:hover { border-color: #0b7a68; background: #f3faf8; }
#card QLabel { background: transparent; }
#cardTitle { font-weight: 600; font-size: 11pt; }
QPushButton { background: #ffffff; border: 1px solid #c5d2cf; border-radius: 6px; padding: 8px 16px; }
QPushButton:hover { background: #eef4f2; }
QPushButton:focus { border-color: #0b7a68; }
QPushButton:disabled { color: #93a19f; background: #eef1f0; border-color: #dde6e4; }
#primary { background: #0b7a68; color: #ffffff; border-color: #0b7a68; font-weight: 600; }
#primary:hover { background: #096455; }
#primary:disabled { background: #a9c9c3; border-color: #a9c9c3; color: #ffffff; }
QTreeWidget { background: #ffffff; border: 1px solid #dde6e4; border-radius: 8px; outline: 0;
    alternate-background-color: #f8fbfa; }
QTreeWidget::item { padding: 6px 4px; }
QTreeWidget::item:disabled { color: #93a19f; }
QTreeWidget::item:selected { background: #2f5f58; color: #ffffff; }
QTreeWidget::indicator, QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #8fa3a0; border-radius: 3px;
    background: #ffffff; }
QTreeWidget::indicator:checked, QCheckBox::indicator:checked { background: #0b7a68; border-color: #0b7a68; image: url("CHECK"); }
QTreeWidget::indicator:indeterminate { background: #8fc4ba; border-color: #0b7a68; }
QTreeWidget::indicator:checked:selected { border-color: #ffffff; }
QMenu { background: #ffffff; border: 1px solid #c5d2cf; padding: 4px; }
QMenu::item { padding: 7px 22px; }
QMenu::item:selected { background: #d9eeea; }
QMenu::item:disabled { color: #93a19f; }
QCheckBox { spacing: 7px; }
QCheckBox:focus { color: #0b7a68; }
QTableView { background: #ffffff; border: 1px solid #dde6e4; border-radius: 8px; outline: 0;
    alternate-background-color: #f8fbfa; gridline-color: transparent;
    selection-background-color: #2f5f58; selection-color: #ffffff; }
QTextEdit { background: #ffffff; border: 1px solid #dde6e4; border-radius: 8px; padding: 8px; }
QHeaderView::section { background: #eef3f2; border: none; border-right: 1px solid #b4c4c1; padding: 7px 6px; color: #5b6b69; }
QProgressBar { background: #e3ebe9; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; }
QProgressBar::chunk { background: #0b7a68; border-radius: 4px; }
QProgressBar[level="high"]::chunk { background: #c8442f; }
QLineEdit, QComboBox { background: #ffffff; border: 1px solid #c5d2cf; border-radius: 6px; padding: 7px; }
QLineEdit:focus, QComboBox:focus { border-color: #0b7a68; }
""".replace("CHECK", CHECK)
