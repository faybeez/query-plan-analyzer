import sys
from PySide6.QtWidgets import QApplication
from interface import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("SC3020 Project 2")
    app.setStyle("Fusion")

    # setting style
    try:
        with open("stylesheet.css", "r") as file:
            app.setStyleSheet(file.read())
    except FileNotFoundError:
        print("Style file not found, running with default theme.")

    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
