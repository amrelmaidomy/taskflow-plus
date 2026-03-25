from __future__ import annotations

import csv
import io
import json
import os
from datetime import datetime, date, timedelta
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = BASE_DIR / "uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "pdf", "doc", "docx", "txt", "csv"}

app = Flask(__name__)

app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL",
    "sqlite:///tasks.db"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = str(UPLOAD_FOLDER)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"


# -----------------------------
# Database models
# -----------------------------
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default="user", nullable=False)
    points = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    tasks = db.relationship("Task", backref="owner", lazy=True, cascade="all, delete-orphan")
    logs = db.relationship("ActivityLog", backref="actor", lazy=True, cascade="all, delete-orphan")

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class TaskTag(db.Model):
    __tablename__ = "task_tag"
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), primary_key=True)
    tag_id = db.Column(db.Integer, db.ForeignKey("tag.id"), primary_key=True)


class Tag(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)


class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    category = db.Column(db.String(100), default="General")
    priority = db.Column(db.String(20), default="medium")
    due_date = db.Column(db.Date, nullable=True)
    reminder_at = db.Column(db.DateTime, nullable=True)
    completed = db.Column(db.Boolean, default=False)
    order_index = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    subtasks = db.relationship("Subtask", backref="task", lazy=True, cascade="all, delete-orphan")
    attachments = db.relationship("Attachment", backref="task", lazy=True, cascade="all, delete-orphan")
    tags = db.relationship("Tag", secondary="task_tag", lazy="subquery", backref=db.backref("tasks", lazy=True))

    @property
    def progress(self) -> int:
        if not self.subtasks:
            return 100 if self.completed else 0
        done = sum(1 for s in self.subtasks if s.completed)
        return int((done / len(self.subtasks)) * 100)

    @property
    def is_overdue(self) -> bool:
        return bool(self.due_date and self.due_date < date.today() and not self.completed)


class Subtask(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    completed = db.Column(db.Boolean, default=False)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False)


class Attachment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False)


class ActivityLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    action = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)


# -----------------------------
# Helpers
# -----------------------------
@login_manager.user_loader
def load_user(user_id: str):
    return db.session.get(User, int(user_id))


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def admin_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash("Admin access required.", "danger")
            return redirect(url_for("dashboard"))
        return func(*args, **kwargs)

    return wrapper


def log_action(message: str) -> None:
    if current_user.is_authenticated:
        db.session.add(ActivityLog(action=message, user_id=current_user.id))
        db.session.commit()


def parse_date(value: str | None):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_datetime_local(value: str | None):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError:
        return None


def assign_tags(task: Task, tags_string: str) -> None:
    names = {t.strip().lstrip("#") for t in tags_string.split(",") if t.strip()}
    task.tags.clear()
    for name in sorted(names):
        tag = Tag.query.filter_by(name=name).first()
        if not tag:
            tag = Tag(name=name)
            db.session.add(tag)
        task.tags.append(tag)


def award_points(user: User, points: int) -> None:
    user.points += points
    db.session.commit()


def get_badges(user: User) -> list[str]:
    completed_count = Task.query.filter_by(user_id=user.id, completed=True).count()
    badges: list[str] = []
    if completed_count >= 1:
        badges.append("First Win")
    if completed_count >= 10:
        badges.append("Completed 10 Tasks")
    if completed_count >= 25:
        badges.append("Productivity 25")
    if user.points >= 100:
        badges.append("100 Points")
    if user.points >= 250:
        badges.append("250 Points")
    return badges


def base_task_query():
    if current_user.is_admin and request.args.get("scope") == "all":
        return Task.query
    return Task.query.filter_by(user_id=current_user.id)


def ensure_admin():
    if User.query.count() == 0:
        admin = User(username="admin", email="admin@example.com", role="admin")
        admin.set_password("admin123")
        db.session.add(admin)
        db.session.commit()


# -----------------------------
# Auth routes
# -----------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not username or not email or not password:
            flash("Please fill all fields.", "danger")
            return redirect(url_for("register"))
        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash("Username or email already exists.", "warning")
            return redirect(url_for("register"))
        user = User(username=username, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash("Account created. Please log in.", "success")
        return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            login_user(user)
            flash("Welcome back.", "success")
            log_action("Logged in")
            return redirect(url_for("dashboard"))
        flash("Invalid credentials.", "danger")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    log_action("Logged out")
    logout_user()
    flash("Logged out.", "info")
    return redirect(url_for("login"))


# -----------------------------
# Main app
# -----------------------------
@app.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    query = request.args.get("q", "").strip()
    status = request.args.get("status", "all")
    category = request.args.get("category", "")
    priority = request.args.get("priority", "")
    tag_filter = request.args.get("tag", "").strip().lstrip("#")

    tasks_query = base_task_query().order_by(Task.completed.asc(), Task.order_index.asc(), Task.due_date.asc().nullslast(), Task.created_at.desc())

    if query:
        tasks_query = tasks_query.filter(
            db.or_(Task.title.ilike(f"%{query}%"), Task.description.ilike(f"%{query}%"), Task.category.ilike(f"%{query}%"))
        )
    if status == "open":
        tasks_query = tasks_query.filter_by(completed=False)
    elif status == "completed":
        tasks_query = tasks_query.filter_by(completed=True)
    elif status == "today":
        tasks_query = tasks_query.filter_by(due_date=date.today())
    elif status == "overdue":
        tasks_query = tasks_query.filter(Task.due_date < date.today(), Task.completed.is_(False))
    elif status == "reminders":
        now = datetime.utcnow()
        upcoming = now + timedelta(days=1)
        tasks_query = tasks_query.filter(Task.reminder_at.isnot(None), Task.reminder_at <= upcoming, Task.completed.is_(False))

    if category:
        tasks_query = tasks_query.filter_by(category=category)
    if priority:
        tasks_query = tasks_query.filter_by(priority=priority)
    if tag_filter:
        tasks_query = tasks_query.join(Task.tags).filter(Tag.name == tag_filter)

    tasks = tasks_query.all()
    all_tasks = base_task_query().all()
    categories = sorted({t.category for t in base_task_query().all() if t.category})
    tags = Tag.query.order_by(Tag.name.asc()).all()

    stats = {
        "total": len(all_tasks),
        "completed": sum(1 for t in all_tasks if t.completed),
        "open": sum(1 for t in all_tasks if not t.completed),
        "overdue": sum(1 for t in all_tasks if t.is_overdue),
    }
    stats["progress"] = int((stats["completed"] / stats["total"]) * 100) if stats["total"] else 0

    reminders = [
        t for t in all_tasks
        if t.reminder_at and not t.completed and t.reminder_at <= datetime.utcnow() + timedelta(hours=24)
    ]

    return render_template(
        "dashboard.html",
        tasks=tasks,
        stats=stats,
        categories=categories,
        tags=tags,
        reminders=sorted(reminders, key=lambda x: x.reminder_at or datetime.max),
        badges=get_badges(current_user),
    )


@app.route("/task/add", methods=["POST"])
@login_required
def add_task():
    title = request.form.get("title", "").strip()
    if not title:
        flash("Task title is required.", "danger")
        return redirect(url_for("dashboard"))

    task = Task(
        title=title,
        description=request.form.get("description", "").strip(),
        category=request.form.get("category", "General").strip() or "General",
        priority=request.form.get("priority", "medium"),
        due_date=parse_date(request.form.get("due_date")),
        reminder_at=parse_datetime_local(request.form.get("reminder_at")),
        user_id=current_user.id,
        order_index=Task.query.filter_by(user_id=current_user.id).count() + 1,
    )
    db.session.add(task)
    assign_tags(task, request.form.get("tags", ""))
    db.session.commit()

    subtask_titles = [s.strip() for s in request.form.get("subtasks", "").splitlines() if s.strip()]
    for sub in subtask_titles:
        db.session.add(Subtask(title=sub, task_id=task.id))
    db.session.commit()

    if "attachment" in request.files:
        file = request.files["attachment"]
        if file and file.filename and allowed_file(file.filename):
            original_name = secure_filename(file.filename)
            stored_name = f"{task.id}_{int(datetime.utcnow().timestamp())}_{original_name}"
            file.save(UPLOAD_FOLDER / stored_name)
            db.session.add(Attachment(original_name=original_name, stored_name=stored_name, task_id=task.id))
            db.session.commit()

    log_action(f"Added task: {task.title}")
    flash("Task added successfully.", "success")
    return redirect(url_for("dashboard"))


@app.route("/task/<int:task_id>/toggle")
@login_required
def toggle_task(task_id: int):
    task = Task.query.get_or_404(task_id)
    if not (current_user.is_admin or task.user_id == current_user.id):
        flash("Access denied.", "danger")
        return redirect(url_for("dashboard"))
    task.completed = not task.completed
    task.completed_at = datetime.utcnow() if task.completed else None
    db.session.commit()
    if task.completed:
        award_points(task.owner, 10)
        log_action(f"Completed task: {task.title}")
    else:
        log_action(f"Reopened task: {task.title}")
    return redirect(url_for("dashboard"))


@app.route("/subtask/<int:subtask_id>/toggle")
@login_required
def toggle_subtask(subtask_id: int):
    subtask = Subtask.query.get_or_404(subtask_id)
    task = subtask.task
    if not (current_user.is_admin or task.user_id == current_user.id):
        flash("Access denied.", "danger")
        return redirect(url_for("dashboard"))
    subtask.completed = not subtask.completed
    db.session.commit()
    if task.subtasks and all(s.completed for s in task.subtasks):
        task.completed = True
        task.completed_at = datetime.utcnow()
        db.session.commit()
    log_action(f"Updated subtask in: {task.title}")
    return redirect(url_for("dashboard"))


@app.route("/task/<int:task_id>/edit", methods=["GET", "POST"])
@login_required
def edit_task(task_id: int):
    task = Task.query.get_or_404(task_id)
    if not (current_user.is_admin or task.user_id == current_user.id):
        flash("Access denied.", "danger")
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        task.title = request.form.get("title", task.title).strip()
        task.description = request.form.get("description", "").strip()
        task.category = request.form.get("category", "General").strip() or "General"
        task.priority = request.form.get("priority", "medium")
        task.due_date = parse_date(request.form.get("due_date"))
        task.reminder_at = parse_datetime_local(request.form.get("reminder_at"))
        assign_tags(task, request.form.get("tags", ""))

        Subtask.query.filter_by(task_id=task.id).delete()
        subtask_titles = [s.strip() for s in request.form.get("subtasks", "").splitlines() if s.strip()]
        for sub in subtask_titles:
            db.session.add(Subtask(title=sub, task_id=task.id))

        if "attachment" in request.files:
            file = request.files["attachment"]
            if file and file.filename and allowed_file(file.filename):
                original_name = secure_filename(file.filename)
                stored_name = f"{task.id}_{int(datetime.utcnow().timestamp())}_{original_name}"
                file.save(UPLOAD_FOLDER / stored_name)
                db.session.add(Attachment(original_name=original_name, stored_name=stored_name, task_id=task.id))

        db.session.commit()
        log_action(f"Edited task: {task.title}")
        flash("Task updated.", "success")
        return redirect(url_for("dashboard"))

    return render_template("edit_task.html", task=task)


@app.route("/task/<int:task_id>/delete")
@login_required
def delete_task(task_id: int):
    task = Task.query.get_or_404(task_id)
    if not (current_user.is_admin or task.user_id == current_user.id):
        flash("Access denied.", "danger")
        return redirect(url_for("dashboard"))
    title = task.title
    db.session.delete(task)
    db.session.commit()
    log_action(f"Deleted task: {title}")
    flash("Task deleted.", "info")
    return redirect(url_for("dashboard"))


@app.route("/attachment/<int:attachment_id>/download")
@login_required
def download_attachment(attachment_id: int):
    att = Attachment.query.get_or_404(attachment_id)
    task = att.task
    if not (current_user.is_admin or task.user_id == current_user.id):
        flash("Access denied.", "danger")
        return redirect(url_for("dashboard"))
    return send_file(UPLOAD_FOLDER / att.stored_name, as_attachment=True, download_name=att.original_name)


@app.route("/calendar")
@login_required
def calendar_view():
    tasks = base_task_query().filter(Task.due_date.isnot(None)).order_by(Task.due_date.asc()).all()
    events = [
        {
            "title": task.title,
            "date": task.due_date.isoformat(),
            "priority": task.priority,
            "completed": task.completed,
        }
        for task in tasks
    ]
    return render_template("calendar.html", events=events)


@app.route("/logs")
@login_required
def logs():
    logs_query = ActivityLog.query.order_by(ActivityLog.created_at.desc())
    if not current_user.is_admin:
        logs_query = logs_query.filter_by(user_id=current_user.id)
    return render_template("logs.html", logs=logs_query.limit(200).all())


@app.route("/admin")
@login_required
@admin_required
def admin_panel():
    users = User.query.order_by(User.created_at.desc()).all()
    tasks = Task.query.order_by(Task.created_at.desc()).limit(100).all()
    return render_template("admin.html", users=users, tasks=tasks)


@app.route("/export/json")
@login_required
def export_json():
    tasks = base_task_query().all()
    payload = []
    for task in tasks:
        payload.append(
            {
                "title": task.title,
                "description": task.description,
                "category": task.category,
                "priority": task.priority,
                "due_date": task.due_date.isoformat() if task.due_date else "",
                "reminder_at": task.reminder_at.isoformat() if task.reminder_at else "",
                "completed": task.completed,
                "tags": [tag.name for tag in task.tags],
                "subtasks": [{"title": sub.title, "completed": sub.completed} for sub in task.subtasks],
            }
        )
    buffer = io.BytesIO(json.dumps(payload, indent=2).encode("utf-8"))
    return send_file(buffer, as_attachment=True, download_name="tasks_export.json", mimetype="application/json")


@app.route("/export/csv")
@login_required
def export_csv():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["title", "description", "category", "priority", "due_date", "reminder_at", "completed", "tags"])
    for task in base_task_query().all():
        writer.writerow([
            task.title,
            task.description,
            task.category,
            task.priority,
            task.due_date.isoformat() if task.due_date else "",
            task.reminder_at.isoformat() if task.reminder_at else "",
            task.completed,
            ",".join(tag.name for tag in task.tags),
        ])
    buffer = io.BytesIO(output.getvalue().encode("utf-8"))
    return send_file(buffer, as_attachment=True, download_name="tasks_export.csv", mimetype="text/csv")


@app.route("/import", methods=["POST"])
@login_required
def import_tasks():
    file = request.files.get("import_file")
    if not file or not file.filename:
        flash("Choose a file first.", "warning")
        return redirect(url_for("dashboard"))

    filename = file.filename.lower()
    created = 0
    try:
        if filename.endswith(".json"):
            data = json.load(file)
            for row in data:
                task = Task(
                    title=row.get("title", "Untitled"),
                    description=row.get("description", ""),
                    category=row.get("category", "General"),
                    priority=row.get("priority", "medium"),
                    due_date=parse_date(row.get("due_date", "")),
                    reminder_at=datetime.fromisoformat(row["reminder_at"]) if row.get("reminder_at") else None,
                    completed=bool(row.get("completed", False)),
                    user_id=current_user.id,
                    order_index=Task.query.filter_by(user_id=current_user.id).count() + created + 1,
                )
                db.session.add(task)
                db.session.flush()
                assign_tags(task, ",".join(row.get("tags", [])))
                for sub in row.get("subtasks", []):
                    db.session.add(Subtask(title=sub.get("title", "Subtask"), completed=bool(sub.get("completed", False)), task_id=task.id))
                created += 1
        elif filename.endswith(".csv"):
            stream = io.StringIO(file.stream.read().decode("utf-8"))
            reader = csv.DictReader(stream)
            for row in reader:
                task = Task(
                    title=row.get("title", "Untitled"),
                    description=row.get("description", ""),
                    category=row.get("category", "General"),
                    priority=row.get("priority", "medium"),
                    due_date=parse_date(row.get("due_date", "")),
                    reminder_at=datetime.fromisoformat(row["reminder_at"]) if row.get("reminder_at") else None,
                    completed=str(row.get("completed", "False")).lower() == "true",
                    user_id=current_user.id,
                    order_index=Task.query.filter_by(user_id=current_user.id).count() + created + 1,
                )
                db.session.add(task)
                db.session.flush()
                assign_tags(task, row.get("tags", ""))
                created += 1
        else:
            flash("Only CSV or JSON is supported.", "danger")
            return redirect(url_for("dashboard"))

        db.session.commit()
        log_action(f"Imported {created} tasks")
        flash(f"Imported {created} tasks successfully.", "success")
    except Exception as exc:
        db.session.rollback()
        flash(f"Import failed: {exc}", "danger")
    return redirect(url_for("dashboard"))


@app.route("/theme", methods=["POST"])
@login_required
def theme_toggle():
    return jsonify({"ok": True})


# -----------------------------
# Template filters
# -----------------------------
@app.template_filter("dt")
def format_dt(value):
    if not value:
        return "-"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return str(value)


# -----------------------------
# Boot
# -----------------------------
with app.app_context():
    UPLOAD_FOLDER.mkdir(exist_ok=True)
    db.create_all()
    ensure_admin()


if __name__ == "__main__":
    app.run(debug=True)
