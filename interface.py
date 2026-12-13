from contextlib import closing, redirect_stdout
from html import escape
import json
from pathlib import Path
import sys
import psycopg2
from typing import Any, Callable
from PySide6.QtCore import QEvent, QObject, QProcess, QRegularExpression, QSignalBlocker, Qt, Signal, QThread
from PySide6.QtGui import QBrush, QFontMetrics, QPainter, QPalette, QPen, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QLayout,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QTabWidget,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

import preprocessing
from comparison import Comparator
from preprocessing import validate_query
from classes import DatabaseConfiguration, PlanNode, PlanResult, UserFacingError

GEMINI_MODELS = (
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
)

PLAN_NODE_KINDS = ('table', 'join', 'scan', 'aggregate', 'gather', 'hash', 'sort', 'append', 'materialize', 'limit', 'unique', 'window', 'other')


def style_token(name):
    token = QLabel()
    token.setObjectName(name)
    token.ensurePolished()
    return token


# configures text in textbox for JSON output
class JsonHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self.tokens = QRegularExpression(
            r'("(?:\\.|[^"\\])*")\s*(?=:)|("(?:\\.|[^"\\])*")|'
            r'(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|\b(true|false|null)\b'
        )
        self.formats = []
        for name in ("syntax_keyword", "syntax_string", "syntax_number", "syntax_keyword"):
            text_format = QTextCharFormat()
            token = style_token(name)
            text_format.setForeground(token.palette().color(QPalette.ColorRole.WindowText))
            text_format.setFont(token.font())
            self.formats.append(text_format)

    def highlightBlock(self, text):
        matches = self.tokens.globalMatch(text)
        while matches.hasNext():
            match = matches.next()
            for group, text_format in enumerate(self.formats, start=1):
                if match.capturedStart(group) >= 0:
                    self.setFormat(match.capturedStart(group), match.capturedLength(group), text_format)
                    break

# configures text in textbox for SQL output
class SqlHighlighter(QSyntaxHighlighter):
    """Lightweight SQL syntax highlighting for the query editor."""
    def __init__(self, document):
        super().__init__(document)
        def fmt(name: str):
            result = QTextCharFormat()
            token = style_token(name)
            result.setForeground(token.palette().color(QPalette.ColorRole.WindowText))
            result.setFont(token.font())
            return result
        self._rules = [
            (QRegularExpression(r"\b(?:SELECT|FROM|WHERE|JOIN|INNER|LEFT|RIGHT|FULL|OUTER|ON|AS|WITH|GROUP|BY|ORDER|LIMIT|OFFSET|HAVING|DISTINCT|UNION|ALL|CASE|WHEN|THEN|ELSE|END|AND|OR|NOT|IS|NULL|IN|BETWEEN|EXISTS|ASC|DESC|COUNT|SUM|AVG|MIN|MAX)\b", QRegularExpression.PatternOption.CaseInsensitiveOption), fmt("syntax_keyword")),
            (QRegularExpression(r"'(?:(?:'')|[^'])*'"), fmt("syntax_string")),
            (QRegularExpression(r"\b\d+(?:\.\d+)?\b"), fmt("syntax_number")),
            (QRegularExpression(r"--[^\n]*"), fmt("syntax_comment")),
        ]

    def highlightBlock(self, text: str):
        for expression, text_format in self._rules:
            match_iter = expression.globalMatch(text)
            while match_iter.hasNext():
                match = match_iter.next()
                self.setFormat(match.capturedStart(), match.capturedLength(), text_format)

# helper class for threads in the application 
class TaskThread(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, job: Callable[[], Any]):
        super().__init__()
        self.job = job

    def run(self):
        try:
            self.succeeded.emit(self.job())
        except Exception as exc:
            self.failed.emit(str(exc))

# query editor widget
class QueryEditor(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setPlaceholderText("Enter a SQL query")
        self.setMinimumHeight(150)
        self.setMaximumHeight(220)
        self.highlighter = SqlHighlighter(self.document())

# helper function to add a label and field to a layout
def addFieldToLayout(layout, label: str, field):
    label = QLabel(label)
    label.setProperty("class", "input")
    layout.addWidget(label)
    layout.addWidget(field)

# widget to display JSON output and allow download
class JsonOutput(QWidget):
    def __init__(self, filename):
        super().__init__()
        self.filename = filename

        self.toggle = QToolButton()
        self.toggle.setText("View Raw JSON Output")
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setCheckable(True)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.toggled.connect(self.set_expanded)

        self.download_button = QPushButton("Download JSON")
        self.download_button.setEnabled(False)
        self.download_button.clicked.connect(self.download)

        self.editor = QPlainTextEdit()
        self.editor.setReadOnly(True)
        self.editor.setPlaceholderText("No JSON output yet")
        self.editor.hide()
        self.highlighter = JsonHighlighter(self.editor.document())

        toolbar = QHBoxLayout()
        toolbar.addWidget(self.toggle)
        toolbar.addStretch()
        toolbar.addWidget(self.download_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(toolbar)

    def set_expanded(self, expanded):
        arrow = Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        self.toggle.setArrowType(arrow)
        self.editor.setVisible(expanded)

    def set_json(self, text):
        self.editor.setPlainText(text)
        self.download_button.setEnabled(bool(text))

    def download(self):
        filename, _ = QFileDialog.getSaveFileName(self, "Download JSON", self.filename, "JSON files (*.json)")
        if filename:
            try:
                Path(filename).write_text(self.editor.toPlainText() + "\n", encoding="utf-8")
            except OSError as error:
                QMessageBox.warning(self, "Download failed", str(error))

# tree view to display QEP
class PlanTreeView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.viewport().setMouseTracking(True)
        self.setMinimumHeight(320)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            return True
        if event.type() in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress):
            QToolTip.hideText()
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if event.buttons() != Qt.MouseButton.NoButton:
            return

        item = self.itemAt(event.position().toPoint())
        tooltip = item.toolTip() if item is not None else ""
        if tooltip:
            QToolTip.showText(event.globalPosition().toPoint(), tooltip, self.viewport())
        else:
            QToolTip.hideText()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_pan_bounds()

    def update_pan_bounds(self):
        bounds = self.scene().itemsBoundingRect()
        if not bounds.isEmpty():
            half_width = self.viewport().width() / 2
            half_height = self.viewport().height() / 2
            self.setSceneRect(bounds.adjusted(-half_width, -half_height, half_width, half_height))

    @staticmethod
    def operator_tooltip(node: PlanNode):
        columns = getattr(node, "output_columns", None)
        fields = [
            ("Total cost", node.cost if node.cost is not None else "Unavailable"),
            ("Plan rows", node.rows if node.rows is not None else "Unavailable"),
            ("Filter / condition", node.condition or "None reported"),
        ]
        if node.join_type:
            fields.append(("Join type", node.join_type))
        output = "Unavailable" if columns is None else ", ".join(columns) or "None"
        fields.append(("Output columns", output))
        details = [f"<b>{escape(node.node_type)}</b>"]
        details.extend(f"<b>{label}:</b> {escape(str(value))}" for label, value in fields)
        return "<br>".join(details)

    def set_plan(self, plan: PlanNode):
        QToolTip.hideText()
        scene = self.scene()
        scene.clear()
        font = self.font()
        metrics = QFontMetrics(font)
        text_brush = self.palette().brush(QPalette.ColorRole.Text)
        edge_pen = QPen(self.palette().color(QPalette.ColorRole.Text), 1.5)
        no_pen = QPen(Qt.PenStyle.NoPen)
        level_height = max(80, metrics.height() + 44)
        radius = 12

        def measure(label, kind, children, tooltip):
            text_width = metrics.horizontalAdvance(label)
            label_width = text_width if kind == "table" else 2 * (text_width + radius)
            width = max(label_width + 24, sum(child[3] for child in children))
            return label, kind, children, width, tooltip

        def build(node):
            operation = node.node_type.casefold()
            kind = next(
                (kind for kind in PLAN_NODE_KINDS if kind != "table" and kind in operation),
                "join" if "nested loop" in operation else "other",
            )
            children = [build(child) for child in node.children]
            if node.relation_name:
                tooltip = f"<b>Table:</b> {escape(node.relation_name)}"
                children.append(measure(node.relation_name, "table", [], tooltip))
            return measure(node.node_type, kind, children, self.operator_tooltip(node))

        def draw(branch, left, depth):
            label, kind, children, width, tooltip = branch
            x = left + width / 2
            y = radius + depth * level_height
            child_left = left + (width - sum(child[3] for child in children)) / 2
            for child in children:
                child_x = draw(child, child_left, depth + 1)
                edge = scene.addLine(x, y, child_x, y + level_height, edge_pen)
                edge.setZValue(-1)
                edge.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                child_left += child[3]

            fill = QBrush(style_token(f"plan_{kind}").palette().color(QPalette.ColorRole.WindowText))
            text = scene.addSimpleText(label, font)
            text.setBrush(text_brush)
            text.setToolTip(tooltip)
            text.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            bounds = text.boundingRect()
            if kind == "table":
                marker = scene.addRect(x - 9, y - 9, 18, 18, no_pen, fill)
                text.setPos(x - bounds.width() / 2, y + 13)
            else:
                marker = scene.addEllipse(x - radius, y - radius, radius * 2, radius * 2, no_pen, fill)
                text.setPos(x - radius - bounds.width() - 6, y - bounds.height() / 2)
            marker.setToolTip(tooltip)
            marker.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            return x

        root_x = draw(build(plan), 0, 0)
        self.update_pan_bounds()
        bounds = scene.itemsBoundingRect()
        center_y = min(bounds.center().y(), bounds.top() + self.viewport().height() / 2 - 16)
        self.centerOn(root_x, center_y)

# task to run Gemini AI in a separate process
class GeminiPlanTask(QObject):
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, connection_parameters, query, model):
        super().__init__()
        self.request = json.dumps([connection_parameters, query, model]).encode("utf-8")
        self.canceled = False
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(Path(__file__).resolve().parent))
        self.process.setProgram(sys.executable)
        self.process.setArguments([
            "-c", "from interface import run_gemini_worker; run_gemini_worker()",
        ])
        self.process.started.connect(self.send_request)
        self.process.finished.connect(self.handle_result)
        self.process.errorOccurred.connect(self.handle_process_error)

    def start(self):
        self.process.start()

    def isRunning(self):
        return self.process.state() != QProcess.ProcessState.NotRunning

    def send_request(self):
        if self.canceled:
            self.process.kill()
            return
        self.process.write(self.request)
        self.process.closeWriteChannel()
        self.request = b""

    def cancel(self):
        self.canceled = True
        if self.process.state() == QProcess.ProcessState.Running:
            self.process.kill()

    def handle_process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            if not self.canceled:
                self.failed.emit("Could not start Gemini generation.")
            self.finished.emit()

    def handle_result(self, exit_code, exit_status):
        if not self.canceled:
            try:
                if exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
                    raise ValueError("Gemini generation stopped unexpectedly.")
                result = json.loads(bytes(self.process.readAllStandardOutput()))
                if "error" in result:
                    self.failed.emit(result["error"])
                else:
                    self.succeeded.emit(PlanResult.model_validate(result))
            except (ValueError, KeyError, TypeError):
                self.failed.emit("Gemini generation stopped unexpectedly. Try again.")
        self.finished.emit()

def run_gemini_worker():
    try:
        parameters, query, model = json.load(sys.stdin.buffer)
        with redirect_stdout(sys.stderr):
            try:
                conn = psycopg2.connect(**parameters)
            except psycopg2.Error as error:
                raise UserFacingError("Could not connect to PostgreSQL for Gemini. Check the connection settings.") from error
            with closing(conn):
                conn.autocommit = True
                plan_result = preprocessing.get_ai_plan(query, conn, model)
        result = plan_result.model_dump(mode="json")
    except UserFacingError as error:
        result = {"error": str(error)}
    except Exception:
        result = {"error": "Could not retrieve the Gemini plan. Try again."}
    print(json.dumps(result))

# panel to display the QEP
class PlanPanel(QFrame):
    plan_changed = Signal()

    def __init__(self, title, button_text, filename, control=None, cancellable=False):
        super().__init__()
        self.setObjectName("planPanel")
        self.task = None
        self.plan_result = None
        self.plan_context = None

        heading = QLabel(title)
        heading.setProperty("class", "h1")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.run_button = QPushButton(button_text)
        toolbar = QHBoxLayout()
        if control is not None:
            toolbar.addWidget(control)
        toolbar.addStretch()
        toolbar.addWidget(self.run_button)
        self.cancel_button = None
        if cancellable:
            self.cancel_button = QPushButton("Cancel")
            self.cancel_button.setEnabled(False)
            self.cancel_button.clicked.connect(self.cancel)
            toolbar.addWidget(self.cancel_button)
        if control is None:
            toolbar.addStretch()

        self.tree = PlanTreeView()

        self.status = QLabel("Run a query to view its execution plan.")
        self.status.setProperty("class", "input")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setWordWrap(True)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)

        self.result = QStackedWidget()
        self.result.setObjectName("planResult")
        self.result.addWidget(self.tree)
        self.result.addWidget(self.status)
        self.result.addWidget(self.progress)
        self.result.setCurrentWidget(self.status)

        self.output = JsonOutput(filename)
        plan_area = QWidget()
        plan_layout = QVBoxLayout(plan_area)
        plan_layout.setContentsMargins(0, 0, 0, 0)
        plan_layout.addWidget(self.result, 1)
        plan_layout.addWidget(self.output)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setObjectName("planSplitter")
        self.splitter.setHandleWidth(8)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(plan_area)
        self.splitter.addWidget(self.output.editor)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([300, 140])

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addLayout(toolbar)
        layout.addWidget(self.splitter, 1)

    def start(self, task):
        self.plan_result = None
        self.plan_changed.emit()
        self.output.set_json("")
        self.result.setCurrentWidget(self.progress)
        self.run_button.setEnabled(False)
        if self.cancel_button is not None:
            self.cancel_button.setEnabled(True)
        self.task = task
        self.task.succeeded.connect(self.show_plan)
        self.task.failed.connect(self.show_error)
        self.task.finished.connect(self.finish)
        self.task.start()

    def cancel(self):
        self.cancel_button.setEnabled(False)
        self.show_error("AI generation canceled.")
        self.task.cancel()

    def finish(self):
        self.task.deleteLater()
        self.task = None
        self.run_button.setEnabled(True)
        if self.cancel_button is not None:
            self.cancel_button.setEnabled(False)

    def show_error(self, message):
        self.plan_result = None
        self.plan_changed.emit()
        self.output.set_json("")
        self.status.setText(message)
        self.result.setCurrentWidget(self.status)

    def show_plan(self, result: PlanResult | None):
        if result is None:
            self.show_error("PostgreSQL did not return an execution plan.")
            return
        self.output.set_json(result.raw_json)
        self.result.setCurrentWidget(self.tree)
        self.tree.set_plan(result.plan)
        self.plan_result = result
        self.plan_changed.emit()

# query page widget
class QueryPage(QWidget):
    def __init__(self, db_config=None):
        super().__init__()
        self.db_config = db_config
        self.setWindowTitle("Query Page")

        title = QLabel("Query plan dashboard")
        title.setProperty("class", "h1")
        subtitle = QLabel("Compare PostgreSQL and Gemini execution plans · SC3020 Group 2")
        subtitle.setProperty("class", "input")

        self.database_dropdown = QComboBox()
        self.database_dropdown.setPlaceholderText("Select a database")
        self.database_dropdown.setMinimumWidth(180)
        self.database_dropdown.currentTextChanged.connect(self.on_database_changed)

        database_field = QVBoxLayout()
        addFieldToLayout(database_field, "Database", self.database_dropdown)

        self.query_editor = QueryEditor()
        self.model_dropdown = QComboBox()
        self.model_dropdown.addItems(GEMINI_MODELS)

        self.postgres_panel = PlanPanel("PostgreSQL", "Get PostgreSQL QEP", "postgresql-plan.json")
        self.gemini_panel = PlanPanel(
            "Gemini AI", "Retrieve", "gemini-plan.json", self.model_dropdown, cancellable=True,
        )
        self.postgres_panel.run_button.clicked.connect(self.run_postgres)
        self.gemini_panel.run_button.clicked.connect(self.run_gemini)
        self.postgres_panel.plan_changed.connect(self.update_statistics)
        self.gemini_panel.plan_changed.connect(self.update_statistics)
        self.query_editor.textChanged.connect(self.update_statistics)

        self.statistics = QTextBrowser()
        self.statistics_tabs = QTabWidget()
        self.statistics_views = {}
        for name in ("Overview", "Difference scores", "Operators", "Table scans", "Joins"):
            view = self.statistics if name == "Overview" else QTextBrowser()
            self.statistics_views[name] = view
            self.statistics_tabs.addTab(view, name)
        self.statistics_tabs.setMinimumHeight(220)

        weights_card = QFrame()
        weights_card.setObjectName("weightsCard")
        weights_layout = QHBoxLayout(weights_card)
        self.weight_inputs = {}
        for label, key, default in (
            ("Table scans", "weights_leaf_node_diff", 0.3),
            ("Joins", "weight_join_node_diff", 0.3),
            ("Tree depth", "weights_tree_depth", 0.2),
            ("Operator count", "weights_total_nodes", 0.2),
        ):
            field = QDoubleSpinBox()
            field.setRange(0, 1)
            field.setDecimals(2)
            field.setSingleStep(0.05)
            field.setValue(default)
            field.setMinimumWidth(95)
            self.weight_inputs[key] = field
            column = QVBoxLayout()
            addFieldToLayout(column, label, field)
            weights_layout.addLayout(column)
        weight_hint = QLabel("Difference weights\nAutomatically scaled to total 1")
        weight_hint.setProperty("class", "input")
        weights_layout.addWidget(weight_hint)
        self.rerun_comparison_button = QPushButton("Rerun comparison")
        self.rerun_comparison_button.setToolTip("Recalculate statistics using the current weights and retrieved plans.")
        self.rerun_comparison_button.clicked.connect(self.rerun_comparison)
        weights_layout.addWidget(self.rerun_comparison_button)
        self.update_statistics()

        panels = QHBoxLayout()
        panels.setSpacing(16)
        panels.addWidget(self.postgres_panel, 1)
        panels.addWidget(self.gemini_panel, 1)

        content = QWidget()
        content.setObjectName("dashboardContent")
        content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(content)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addLayout(database_field)
        layout.setAlignment(database_field, Qt.AlignmentFlag.AlignLeft)
        addFieldToLayout(layout, "SQL Query", self.query_editor)
        plan_area = QWidget()
        plan_area.setMinimumHeight(500)
        plan_area.setLayout(panels)
        statistics_area = QWidget()
        statistics_area.setMinimumHeight(380)
        statistics_layout = QVBoxLayout(statistics_area)
        statistics_layout.setContentsMargins(0, 0, 0, 0)
        statistics_heading = QLabel("Plan statistics and comparison")
        statistics_heading.setProperty("class", "h1")
        statistics_layout.addWidget(statistics_heading)
        statistics_layout.addWidget(weights_card)
        statistics_layout.addWidget(self.statistics_tabs)
        dashboard = QSplitter(Qt.Orientation.Vertical)
        dashboard.addWidget(plan_area)
        dashboard.addWidget(statistics_area)
        dashboard.setChildrenCollapsible(False)
        dashboard.setSizes([500, 380])
        layout.addWidget(dashboard, 1)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("dashboardScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidget(content)
        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.addWidget(self.scroll_area)

    def rerun_comparison(self):
        self.update_statistics()
        self.statistics_tabs.setCurrentWidget(self.statistics_views["Difference scores"])

    def update_statistics(self):
        if not hasattr(self, "statistics"):
            return
        for view in self.statistics_views.values():
            view.setPlainText("Retrieve both plans for the current query to compare them.")
        context = (
            self.database_dropdown.currentText(),
            self.query_editor.toPlainText().strip().rstrip(";").strip(),
        )
        panels = (self.postgres_panel, self.gemini_panel)
        plans = [
            panel.plan_result if panel.plan_context == context else None
            for panel in panels
        ]
        if not any(plan is not None for plan in plans):
            self.statistics.setPlainText("Retrieve execution plans for the current query to view statistics.")
            return

        def display(value):
            return escape(str(value)) if value is not None else "Unavailable"

        def table(headers, rows):
            heading = "".join(f"<th align='left'>{escape(label)}</th>" for label in headers)
            body = "".join(
                "<tr>" + "".join(f"<td>{display(value)}</td>" for value in row) + "</tr>"
                for row in rows
            )
            header_color = style_token("statisticsHeader").palette().color(QPalette.ColorRole.Window).name()
            return f"<table width='100%' cellspacing='6' cellpadding='6'><tr bgcolor='{header_color}'>{heading}</tr>{body}</table>"

        postgres, ai = plans
        comparator = Comparator(postgres or ai, ai or postgres)
        report = comparator.get_report()
        profiles = [
            report["postgres_query_plan"] if postgres is not None else {},
            report["ai_query_plan"] if ai is not None else {},
        ]
        html = table(
            ("Statistic", "PostgreSQL", "Gemini AI"),
            [(label, *(profile.get(key) for profile in profiles)) for label, key in (
                ("Tree depth", "tree_depth"),
                ("Total operators", "total_node_count"),
                ("Estimated total cost", "total_cost"),
                ("Estimated output rows", "rows_at_end"),
            )],
        )
        operators = sorted(set().union(*(profile.get("operator_counts", {}) for profile in profiles)))
        self.statistics.setHtml(html)
        self.statistics_views["Operators"].setHtml(table(
            ("Operator", "PostgreSQL", "Gemini AI"),
            [(operator, *(profile.get("operator_counts", {}).get(operator, 0) if profile else None
                           for profile in profiles)) for operator in operators],
        ))
        if postgres is None or ai is None:
            return

        scans = comparator.get_compare_table_scans()
        joins = comparator.get_compare_join_scans()
        weights = {key: field.value() for key, field in self.weight_inputs.items()}
        total_weight = sum(weights.values())
        try:
            scores = comparator.get_diff_score(**{key: value / total_weight for key, value in weights.items()}) if total_weight else None
        except ZeroDivisionError:
            self.statistics_views["Difference scores"].setPlainText("Difference scores are unavailable for plans without table scans.")
        else:
            if scores is None:
                self.statistics_views["Difference scores"].setPlainText("Set at least one weight above zero to calculate difference scores.")
            else:
                self.statistics_views["Difference scores"].setHtml("<p>0% = identical · 100% = completely different. Weights apply to the overall score.</p>" + table(
                ("Measure", "Difference"),
                [(label, f"{scores[key]:.1%}") for label, key in (
                    ("Overall", "composite_diff_score"), ("Table scans", "scan_diff"),
                    ("Joins", "join_diff"), ("Tree depth", "depth_diff"),
                    ("Operator count", "node_count_diff"),
                )],
                ))
        self.statistics_views["Table scans"].setHtml(table(
            ("Table", "PostgreSQL scan / index / condition", "Gemini scan / index / condition", "Status"),
            [(relation, *(" / ".join(str(entry.get(f"{source}_{key}") or "—")
                                    for key in ("scan", "index", "condition"))
                           for source in ("postgres", "ai")), entry["status"])
             for relation, entry in sorted(scans.items())],
        ) if scans else "<p>No table scans.</p>")
        self.statistics_views["Joins"].setHtml(table(
            ("Joined table groups", "PostgreSQL join / type / condition", "Gemini join / type / condition", "Status"),
            [(" + ".join(sorted("(" + ", ".join(sorted(group)) + ")" for group in signature)),
              *(" / ".join(str(entry.get(f"{source}_{key}") or "—")
                             for key in ("join", "join_type", "join_condition"))
                for source in ("postgres", "ai")), entry["status"])
             for signature, entry in joins.items()],
        ) if joins else "<p>No joins.</p>")

    def set_database_choices(self, databases, default_database):
        with QSignalBlocker(self.database_dropdown):
            self.database_dropdown.clear()
            self.database_dropdown.addItems(databases)
            self.database_dropdown.setCurrentIndex(self.database_dropdown.findText(default_database))

    def on_database_changed(self, database):
        config = self.db_config
        if config is None or not database or database == config.selected_database:
            return

        previous = config.selected_database
        if self.postgres_panel.task is not None:
            self.select_database(previous)
            return

        config.set_credentials(database=database)
        try:
            config.try_connect()
        except UserFacingError as error:
            config.set_credentials(database=previous)
            self.select_database(previous)
            message = f"Could not switch to {database}. {error}"
            try:
                config.get_connection()
            except UserFacingError as restore_error:
                message += f"\nCould not reconnect to {previous}. {restore_error}"
            QMessageBox.warning(self, "Database switch failed", message)
            return

        if self.gemini_panel.cancel_button.isEnabled():
            self.gemini_panel.cancel()
        for panel in (self.postgres_panel, self.gemini_panel):
            panel.show_error("Run a query to view its execution plan.")

    def select_database(self, database):
        with QSignalBlocker(self.database_dropdown):
            self.database_dropdown.setCurrentIndex(self.database_dropdown.findText(database))

    def start_plan(self, panel, make_task):
        if self.db_config is None:
            panel.show_error("Connect to PostgreSQL first.")
            return

        try:
            query = validate_query(self.query_editor.toPlainText())
        except ValueError as error:
            panel.show_error(str(error))
            return

        try:
            task = make_task(query)
        except UserFacingError as error:
            panel.show_error(str(error))
            return
        if panel is self.postgres_panel:
            self.database_dropdown.setEnabled(False)
            task.finished.connect(self.enable_database_selection)
        panel.plan_context = (self.database_dropdown.currentText(), query.strip().rstrip(";").strip())
        panel.start(task)

    def enable_database_selection(self):
        self.database_dropdown.setEnabled(True)

    def run_postgres(self):
        def make_task(query):
            conn = self.db_config.get_connection()

            def retrieve():
                try:
                    return preprocessing.get_postgres_plan(query, conn)
                except UserFacingError:
                    raise
                except Exception as error:
                    raise UserFacingError("Could not retrieve the PostgreSQL plan. Try again.") from error

            return TaskThread(retrieve)

        self.start_plan(self.postgres_panel, make_task)

    def run_gemini(self):
        model = self.model_dropdown.currentText()

        self.start_plan(
            self.gemini_panel,
            lambda query: GeminiPlanTask(self.db_config.connection_parameters(), query, model),
        )

# login page widget
class LoginPage(QWidget):
    def __init__(self, login):
        super().__init__()
        self.setWindowTitle("Login Page")
        self.setGeometry(100, 100, 400, 300)
        self.login = login

        # login card
        login_card = QWidget()
        lg_layout = QVBoxLayout()
        lg_layout.addStretch()
        title = QLabel("Login")
        title.setProperty("class", "h1")
        lg_layout.addWidget(title)

        self.host_input = QLineEdit("localhost")
        addFieldToLayout(lg_layout, "Host:", self.host_input)

        self.port_input = QLineEdit("5432")
        addFieldToLayout(lg_layout, "Port:", self.port_input)

        self.database_input = QLineEdit("postgres")
        addFieldToLayout(lg_layout, "Database:", self.database_input)

        self.user_input = QLineEdit("postgres")
        addFieldToLayout(lg_layout, "User:", self.user_input)

        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.Password)
        addFieldToLayout(lg_layout, "Password:", self.password_input)

        # submit button
        submit_button = QPushButton("Submit")
        submit_button.clicked.connect(self.submit)
        lg_layout.addWidget(submit_button)

        login_card.setLayout(lg_layout)
        lg_layout.addStretch()

        layout = QHBoxLayout()
        layout.addStretch()
        layout.addWidget(login_card)
        layout.addStretch()

        # set the layout
        self.setLayout(layout)

    def submit(self):
        # get the input values
        host = self.host_input.text()
        port = self.port_input.text()
        database = self.database_input.text()
        user = self.user_input.text()
        password = self.password_input.text()

        # update the database configuration
        self.login(host, port, database, user, password)

# main window, controls the pages and db config
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SC3020 Project 2")
        self.setGeometry(100, 60, 1180, 900)

        self.db_config: DatabaseConfiguration | None = None

        self.stack = QStackedWidget()

        #add pages
        self.stack.addWidget(LoginPage(self.login))
        self.query_page = QueryPage()
        self.stack.addWidget(self.query_page)

        self.stack.setCurrentIndex(0) # always start at login page

        # set central widget
        self.setCentralWidget(self.stack)

    def closeEvent(self, event):
        for panel in (self.query_page.postgres_panel, self.query_page.gemini_panel):
            if panel.task is not None and panel.task.isRunning():
                event.ignore()
                return
        if self.db_config is not None:
            self.db_config.close_connection()
        super().closeEvent(event)

    def login(self, host: str, port: int, database: str, user: str, password: str) -> bool:
        first_attempt = self.db_config is None
        if first_attempt:
            self.db_config = DatabaseConfiguration(host, port, database, user, password)
        else:
            self.db_config.set_credentials(host=host, port=port, database=database, user=user, password=password)

        try:
            self.db_config.try_connect()
        except UserFacingError as error:
            QMessageBox.warning(self, "Login failed", str(error))
            return False

        if not first_attempt or not self.db_config.databases:
            try:
                self.db_config.databases = self.db_config.get_databases()
            except UserFacingError as error:
                self.db_config.databases = []
                QMessageBox.warning(self, "Database discovery failed", str(error))
        self.query_page.db_config = self.db_config
        self.query_page.set_database_choices(self.db_config.databases, database)
        self.stack.setCurrentWidget(self.query_page)
        return True
