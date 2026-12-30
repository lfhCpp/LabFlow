from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

STYLE = """QMainWindow,QWidget{background:#eef3f6;color:#173550;font:14px 'Noto Sans CJK SC','DejaVu Sans'}
  QGroupBox{border:1px solid #cfdae3;border-radius:7px;margin-top:14px;padding:11px 4px 4px}
  QGroupBox::title{left:10px;subcontrol-origin:margin;font-weight:bold}
  QPushButton,QSpinBox,QDoubleSpinBox,QComboBox,QLineEdit{background:white;border:1px solid #c4d3dd;border-radius:5px;padding:5px}
  QPushButton:hover{background:#d8eeea}QPushButton:disabled{color:#96a9ba}
  QTabBar::tab{padding:8px 12px}QTabBar::tab:selected{background:#173550;color:white}
  QPushButton#primary{background:#00786e;color:white;font-weight:bold;padding:8px 16px}
  QPushButton#primary:hover{background:#005f58}QPushButton#primary:disabled{background:#96a9ba}
  QLabel#metric{font-size:19px;font-weight:bold;color:#00786e}
  QProgressBar{border:1px solid #cfdae3;border-radius:5px;background:white;text-align:center}
  QProgressBar::chunk{background:#8bd5c6}
  QPlainTextEdit,QListWidget{background:white;border:1px solid #cfdae3;padding:5px}"""


def action(label, callback, primary=False):
    b = W.QPushButton(label)
    b.clicked.connect(lambda: callback())
    if primary:
        b.setObjectName("primary")
    return b


def label(text="", metric=False):
    widget = W.QLabel(text)
    widget.setTextFormat(C.Qt.PlainText)
    widget.setWordWrap(True)
    widget.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
    if metric:
        widget.setObjectName("metric")
    return widget
