from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLineEdit, QPushButton,
    QLabel, QSizePolicy
)
from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QPixmap

class LoginWidget(QWidget):
    login_requested = Signal(str, str)

    def __init__(self):
        super().__init__()

        main = QVBoxLayout()
        main.setAlignment(Qt.AlignCenter)
        main.setSpacing(12)

        # LOGO
        logo = QLabel()
        pix = QPixmap("assets/logo.png")
        logo.setPixmap(pix.scaled(280, 280, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        logo.setAlignment(Qt.AlignCenter)

        title = QLabel("StonX Exchange")
        title.setAlignment(Qt.AlignCenter)
        title.setObjectName("Title")

        self.login = QLineEdit()
        self.login.setPlaceholderText("Login")

        self.password = QLineEdit()
        self.password.setPlaceholderText("Hasło")
        self.password.setEchoMode(QLineEdit.Password)

        self.button = QPushButton("Zaloguj")

        self.status = QLabel("")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setObjectName("Status")

        main.addWidget(logo)
        main.addWidget(title)
        main.addSpacing(10)
        main.addWidget(self.login)
        main.addWidget(self.password)
        main.addWidget(self.button)
        main.addWidget(self.status)

        self.setLayout(main)

        self.button.clicked.connect(self._login)

    def _login(self):
        self.status.setText("Logowanie...")
        self.login_requested.emit(self.login.text(), self.password.text())
