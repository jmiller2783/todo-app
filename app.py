from flask import Flask, request, jsonify, render_template
from sqlalchemy import create_engine, text
from contextlib import contextmanager
import os

app = Flask(__name__)

# ── Database ──────────────────────────────────────────────────────────────────
# Locally:     uses SQLite (todo.db in this folder)
# On Render:   uses DATABASE_URL pointing to PostgreSQL

_default = 'sqlite:///' + os.path.join(os.path.dirname(__file__), 'todo.db')
DB_URL   = os.environ.get('DATABASE_URL', _default)

# Render provides postgres:// but SQLAlchemy requires postgresql://
if DB_URL.startswith('postgres://'):
    DB_URL = DB_URL.replace('postgres://', 'postgresql://', 1)

IS_SQLITE = DB_URL.startswith('sqlite')

engine = create_engine(
    DB_URL,
    **({'connect_args': {'check_same_thread': False}} if IS_SQLITE else {})
)


@contextmanager
def get_db():
    """Yield a connection that auto-commits on success and rolls back on error."""
    with engine.begin() as conn:
        yield conn


def init_db():
    """Create tables if they don't exist; migrate SQLite for new columns."""
    # SQLite uses INTEGER PRIMARY KEY (auto-increment via ROWID)
    # PostgreSQL uses SERIAL PRIMARY KEY
    pk = 'INTEGER PRIMARY KEY' if IS_SQLITE else 'SERIAL PRIMARY KEY'

    with get_db() as db:
        if IS_SQLITE:
            db.execute(text("PRAGMA foreign_keys = ON"))

        db.execute(text(f"""
            CREATE TABLE IF NOT EXISTS categories (
                id   {pk},
                name TEXT NOT NULL UNIQUE
            )
        """))
        db.execute(text(f"""
            CREATE TABLE IF NOT EXISTS tasks (
                id          {pk},
                text        TEXT    NOT NULL,
                done        INTEGER NOT NULL DEFAULT 0,
                category_id INTEGER NOT NULL,
                due_date    TEXT,
                priority    TEXT    NOT NULL DEFAULT 'medium',
                sort_order  INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
            )
        """))

        # Migrate existing SQLite databases that predate the new columns
        if IS_SQLITE:
            existing = {row[1] for row in db.execute(text("PRAGMA table_info(tasks)"))}
            for col, defn in [
                ('due_date',   'TEXT'),
                ('priority',   "TEXT NOT NULL DEFAULT 'medium'"),
                ('sort_order', 'INTEGER NOT NULL DEFAULT 0'),
            ]:
                if col not in existing:
                    db.execute(text(f"ALTER TABLE tasks ADD COLUMN {col} {defn}"))

        # Seed a default category if the table is empty
        if db.execute(text("SELECT COUNT(*) FROM categories")).scalar() == 0:
            db.execute(text("INSERT INTO categories (name) VALUES ('General')"))


def row_to_dict(row):
    return dict(row._mapping)


# ── HTML page ─────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')


# ── Categories API ────────────────────────────────────────────────────────────

@app.route('/api/categories', methods=['GET'])
def list_categories():
    with get_db() as db:
        rows = db.execute(text("SELECT id, name FROM categories ORDER BY id")).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route('/api/categories', methods=['POST'])
def create_category():
    data = request.get_json() or {}
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'error': 'Name is required'}), 400
    try:
        with get_db() as db:
            cat_id = db.execute(
                text("INSERT INTO categories (name) VALUES (:name) RETURNING id"),
                {'name': name}
            ).scalar()
        return jsonify({'id': cat_id, 'name': name}), 201
    except Exception:
        return jsonify({'error': 'Category already exists'}), 409


@app.route('/api/categories/<int:cat_id>', methods=['DELETE'])
def delete_category(cat_id):
    with get_db() as db:
        if not db.execute(text("SELECT id FROM categories WHERE id = :id"), {'id': cat_id}).fetchone():
            return jsonify({'error': 'Not found'}), 404
        db.execute(text("DELETE FROM categories WHERE id = :id"), {'id': cat_id})
    return jsonify({'ok': True})


# ── Tasks API ─────────────────────────────────────────────────────────────────

TASK_SELECT = text("""
    SELECT t.id, t.text, t.done, t.category_id, c.name AS category_name,
           t.due_date, t.priority, t.sort_order
    FROM   tasks t
    JOIN   categories c ON t.category_id = c.id
""")


@app.route('/api/tasks', methods=['GET'])
def list_tasks():
    cat_id = request.args.get('category_id', type=int)
    with get_db() as db:
        if cat_id:
            rows = db.execute(
                text(str(TASK_SELECT) + "WHERE t.category_id = :cat ORDER BY t.sort_order, t.id"),
                {'cat': cat_id}
            ).fetchall()
        else:
            rows = db.execute(
                text(str(TASK_SELECT) + "ORDER BY t.category_id, t.sort_order, t.id")
            ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@app.route('/api/tasks', methods=['POST'])
def create_task():
    data     = request.get_json() or {}
    text_    = data.get('text', '').strip()
    cat_id   = data.get('category_id')
    due_date = data.get('due_date') or None
    priority = data.get('priority', 'medium')

    if not text_:
        return jsonify({'error': 'Text is required'}), 400
    if not cat_id:
        return jsonify({'error': 'category_id is required'}), 400
    if priority not in ('low', 'medium', 'high'):
        priority = 'medium'

    with get_db() as db:
        max_order = db.execute(
            text("SELECT COALESCE(MAX(sort_order), -1) FROM tasks WHERE category_id = :cat"),
            {'cat': cat_id}
        ).scalar()
        sort_order = max_order + 1

        task_id = db.execute(
            text("INSERT INTO tasks (text, category_id, due_date, priority, sort_order) "
                 "VALUES (:text, :cat, :due, :pri, :ord) RETURNING id"),
            {'text': text_, 'cat': cat_id, 'due': due_date, 'pri': priority, 'ord': sort_order}
        ).scalar()

    return jsonify({
        'id': task_id, 'text': text_, 'done': 0,
        'category_id': cat_id, 'due_date': due_date,
        'priority': priority, 'sort_order': sort_order,
    }), 201


@app.route('/api/tasks/reorder', methods=['POST'])
def reorder_tasks():
    order = (request.get_json() or {}).get('order', [])
    with get_db() as db:
        for i, task_id in enumerate(order):
            db.execute(
                text("UPDATE tasks SET sort_order = :ord WHERE id = :id"),
                {'ord': i, 'id': task_id}
            )
    return jsonify({'ok': True})


@app.route('/api/tasks/<int:task_id>', methods=['PATCH'])
def update_task(task_id):
    data = request.get_json() or {}
    with get_db() as db:
        task = db.execute(
            text("SELECT * FROM tasks WHERE id = :id"), {'id': task_id}
        ).fetchone()
        if not task:
            return jsonify({'error': 'Not found'}), 404

        t        = row_to_dict(task)
        done     = data.get('done',     t['done'])
        due_date = data.get('due_date', t['due_date'])
        priority = data.get('priority', t['priority'])
        if priority not in ('low', 'medium', 'high'):
            priority = t['priority']

        db.execute(
            text("UPDATE tasks SET done = :done, due_date = :due, priority = :pri WHERE id = :id"),
            {'done': int(bool(done)), 'due': due_date or None, 'pri': priority, 'id': task_id}
        )
    return jsonify({'ok': True})


@app.route('/api/tasks/<int:task_id>', methods=['DELETE'])
def delete_task(task_id):
    with get_db() as db:
        db.execute(text("DELETE FROM tasks WHERE id = :id"), {'id': task_id})
    return jsonify({'ok': True})


# ── Run ───────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    init_db()
    print("Starting To-Do app at http://127.0.0.1:5000")
    app.run(debug=True)
