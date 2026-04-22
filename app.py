import os
import io
import re
import sys
import uuid
import random
import shutil
import sqlite3
import threading
import webbrowser
from functools import wraps
from datetime import datetime

import pandas as pd
import qrcode
from flask import (
    Flask, request, jsonify, render_template,
    session, redirect, url_for, send_file
)

ADMIN_PASSWORD = 'akilab'
IS_FROZEN = getattr(sys, 'frozen', False)


def get_bundle_dir():
    if IS_FROZEN:
        return getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_runtime_dir():
    if IS_FROZEN:
        return os.path.join(os.path.dirname(sys.executable), 'runtime_data')
    return os.path.dirname(os.path.abspath(__file__))


def copy_static_assets(source_dir, target_dir):
    if not os.path.isdir(source_dir):
        os.makedirs(target_dir, exist_ok=True)
        return

    for root, dirs, files in os.walk(source_dir):
        rel_path = os.path.relpath(root, source_dir)
        current_target = target_dir if rel_path == '.' else os.path.join(target_dir, rel_path)
        os.makedirs(current_target, exist_ok=True)

        for directory in dirs:
            os.makedirs(os.path.join(current_target, directory), exist_ok=True)

        for filename in files:
            source_path = os.path.join(root, filename)
            target_path = os.path.join(current_target, filename)
            if not os.path.exists(target_path):
                shutil.copy2(source_path, target_path)


BUNDLE_DIR = get_bundle_dir()
RUNTIME_DIR = get_runtime_dir()
TEMPLATE_DIR = os.path.join(BUNDLE_DIR, 'templates')
BUNDLE_STATIC_DIR = os.path.join(BUNDLE_DIR, 'static')
STATIC_DIR = os.path.join(RUNTIME_DIR, 'static')
QR_FOLDER = os.path.join(STATIC_DIR, 'qr_codes')
DB_PATH = os.path.join(RUNTIME_DIR, 'seminar.db')

os.makedirs(RUNTIME_DIR, exist_ok=True)
copy_static_assets(BUNDLE_STATIC_DIR, STATIC_DIR)
os.makedirs(QR_FOLDER, exist_ok=True)

app = Flask(
    __name__,
    template_folder=TEMPLATE_DIR,
    static_folder=STATIC_DIR,
    static_url_path='/static'
)
app.secret_key = 'final_ultimate_fixed_key'


# -----------------------------
# DB
# -----------------------------
def ensure_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    conn.execute("""
        CREATE TABLE IF NOT EXISTS attendees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            seminar_name TEXT,
            company TEXT,
            name TEXT,
            title TEXT,
            qr_code TEXT,
            qr_filename TEXT,
            status INTEGER DEFAULT 0,
            entry_time TEXT,
            exit_time TEXT,
            raffle_num INTEGER
        )
    """)
    conn.commit()

    existing_cols = {
        row['name'] for row in conn.execute("PRAGMA table_info(attendees)").fetchall()
    }

    required_columns = {
        'seminar_name': "TEXT",
        'company': "TEXT",
        'name': "TEXT",
        'title': "TEXT",
        'qr_code': "TEXT",
        'qr_filename': "TEXT",
        'status': "INTEGER DEFAULT 0",
        'entry_time': "TEXT",
        'exit_time': "TEXT",
        'raffle_num': "INTEGER"
    }

    for col, col_type in required_columns.items():
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE attendees ADD COLUMN {col} {col_type}")

    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_attendees_qr_code ON attendees(qr_code)")
    conn.commit()
    conn.close()


def get_db_connection():
    ensure_db()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# -----------------------------
# UTIL
# -----------------------------
def admin_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not session.get('is_admin'):
            if request.path.startswith('/api/'):
                return jsonify({'status': 'error', 'message': '로그인이 필요합니다.'}), 403
            return redirect(url_for('login'))
        return func(*args, **kwargs)
    return wrapper


def clean_text(value):
    if pd.isna(value):
        return ''
    return str(value).strip()


def clean_filename_part(text, default='없음', max_len=8):
    text = str(text or '').strip()
    if not text:
        text = default

    text = re.sub(r'[\\/:*?"<>|]+', '', text)
    text = re.sub(r'\s+', '', text)

    return text[:max_len]


def build_qr_filename(company, name, title):
    company_part = clean_filename_part(company, '소속없음', 8)
    name_part = clean_filename_part(name, '이름없음', 8)
    title_part = clean_filename_part(title, '직위없음', 8)
    return f"{company_part}_{name_part}_{title_part}.png"


def build_unique_qr_filename(qr_folder, company, name, title, exclude_filename=None):
    base_filename = build_qr_filename(company, name, title)
    base_name, ext = os.path.splitext(base_filename)

    if exclude_filename and base_filename == exclude_filename:
        return base_filename

    candidate = base_filename
    count = 2

    while os.path.exists(os.path.join(qr_folder, candidate)):
        if exclude_filename and candidate == exclude_filename:
            return candidate
        candidate = f"{base_name}_{count}{ext}"
        count += 1

    return candidate


def normalize_columns(df):
    df.columns = [str(col).strip() for col in df.columns]
    return df


def find_column(df, aliases):
    normalized = {str(c).strip().lower(): c for c in df.columns}
    for alias in aliases:
        key = alias.strip().lower()
        if key in normalized:
            return normalized[key]
    return None


def resolve_excel_columns(df):
    df = normalize_columns(df)

    seminar_col = find_column(df, ['행사명', '세미나명', 'seminar_name', 'seminar', 'event', '행사'])
    company_col = find_column(df, ['소속', '회사명', '기업명', 'company', '회사', '업체명'])
    name_col = find_column(df, ['이름', '성명', 'name', '참석자명'])
    title_col = find_column(df, ['직위', '직책', 'title', 'position', '직함'])

    missing = []
    if not seminar_col:
        missing.append('행사명')
    if not company_col:
        missing.append('소속')
    if not name_col:
        missing.append('이름')
    if not title_col:
        missing.append('직위')

    return {
        'seminar_col': seminar_col,
        'company_col': company_col,
        'name_col': name_col,
        'title_col': title_col,
        'missing': missing
    }


def make_qr_code_image(qr_text):
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2
    )
    qr.add_data(qr_text)
    qr.make(fit=True)
    return qr.make_image(fill_color="black", back_color="white")


def save_qr_image(qr_code, file_path):
    img = make_qr_code_image(qr_code)
    img.save(file_path)


def generate_unique_qr_code(conn):
    while True:
        qr_text = f"ATD-{uuid.uuid4().hex[:12].upper()}"
        exists = conn.execute(
            "SELECT 1 FROM attendees WHERE qr_code = ?",
            (qr_text,)
        ).fetchone()
        if not exists:
            return qr_text


def get_status_text(status):
    status_map = {
        0: '미입장',
        1: '입장 완료',
        2: '퇴장 완료'
    }
    return status_map.get(int(status or 0), '미입장')


def get_raffle_number(conn):
    total = conn.execute("SELECT COUNT(*) FROM attendees").fetchone()[0]
    used = [
        row[0]
        for row in conn.execute(
            "SELECT raffle_num FROM attendees WHERE raffle_num IS NOT NULL"
        ).fetchall()
    ]
    available = [n for n in range(1, total + 1) if n not in used]
    return random.choice(available) if available else None


def attendee_to_dict(row):
    item = dict(row)
    item['status_text'] = get_status_text(item.get('status'))
    return item


def parse_nullable_int(value):
    value = str(value).strip() if value is not None else ''
    if value == '':
        return None
    return int(value)


def format_now():
    return datetime.now().strftime("%Y.%m.%d - %H:%M")


ensure_db()


def open_browser():
    if not IS_FROZEN:
        return

    port = int(os.environ.get('PORT', '5000'))
    url = f'http://127.0.0.1:{port}/scanner'

    def _open():
        webbrowser.open(url)

    threading.Timer(1.2, _open).start()


# -----------------------------
# PAGE ROUTES
# -----------------------------
@app.route('/')
def home():
    return redirect(url_for('scanner_page'))


@app.route('/scanner')
def scanner_page():
    return render_template('scanner.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    error = ''
    if request.method == 'POST':
        password = request.form.get('password', '').strip()
        if password == ADMIN_PASSWORD:
            session['is_admin'] = True
            return redirect(url_for('admin_page'))
        error = '비밀번호가 올바르지 않습니다.'
    return render_template('login.html', error=error)


@app.route('/logout')
def logout():
    session.pop('is_admin', None)
    return redirect(url_for('scanner_page'))


@app.route('/admin')
@admin_required
def admin_page():
    return render_template('admin.html')


# -----------------------------
# API ROUTES
# -----------------------------
@app.route('/api/health')
def health_check():
    try:
        ensure_db()
        return jsonify({
            'status': 'success',
            'db_path': DB_PATH,
            'qr_folder': QR_FOLDER
        })
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/upload', methods=['POST'])
@admin_required
def upload_excel():
    file = request.files.get('file')
    if not file:
        return jsonify({'status': 'error', 'message': '엑셀 파일이 없습니다.'}), 400

    try:
        df = pd.read_excel(file)
        info = resolve_excel_columns(df)

        if info['missing']:
            return jsonify({
                'status': 'error',
                'message': f"필수 컬럼이 없습니다: {', '.join(info['missing'])}"
            }), 400

        conn = get_db_connection()
        inserted = 0
        skipped = 0

        for _, row in df.iterrows():
            seminar_name = clean_text(row[info['seminar_col']])
            company = clean_text(row[info['company_col']])
            name = clean_text(row[info['name_col']])
            title = clean_text(row[info['title_col']])

            if not name:
                skipped += 1
                continue

            duplicate = conn.execute("""
                SELECT id FROM attendees
                WHERE seminar_name = ? AND company = ? AND name = ? AND title = ?
            """, (seminar_name, company, name, title)).fetchone()

            if duplicate:
                skipped += 1
                continue

            qr_code = generate_unique_qr_code(conn)
            qr_filename = build_unique_qr_filename(QR_FOLDER, company, name, title)
            qr_path = os.path.join(QR_FOLDER, qr_filename)
            save_qr_image(qr_code, qr_path)

            conn.execute("""
                INSERT INTO attendees (
                    seminar_name, company, name, title, qr_code, qr_filename,
                    status, entry_time, exit_time, raffle_num
                ) VALUES (?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL)
            """, (seminar_name, company, name, title, qr_code, qr_filename))

            inserted += 1

        conn.commit()
        conn.close()

        return jsonify({
            'status': 'success',
            'message': f'{inserted}명 등록 완료 / {skipped}명 건너뜀'
        })

    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/checkin', methods=['POST'])
def checkin():
    data = request.get_json(silent=True) or {}
    qr_text = str(data.get('qr_data', '')).strip()

    if not qr_text:
        return jsonify({'status': 'error', 'message': 'QR 데이터가 비어 있습니다.'}), 400

    conn = get_db_connection()
    attendee = conn.execute(
        "SELECT * FROM attendees WHERE qr_code = ?",
        (qr_text,)
    ).fetchone()

    if not attendee:
        conn.close()
        return jsonify({'status': 'error', 'message': '미등록 명단'}), 404

    now_full = format_now()
    action = None
    message = None

    if attendee['status'] == 0:
        raffle_num = get_raffle_number(conn)
        conn.execute("""
            UPDATE attendees
            SET status = 1,
                entry_time = ?,
                raffle_num = ?
            WHERE qr_code = ?
        """, (now_full, raffle_num, qr_text))
        action = 'checkin'
        message = '입장 처리되었습니다.'

    elif attendee['status'] == 1:
        conn.execute("""
            UPDATE attendees
            SET status = 2,
                exit_time = ?
            WHERE qr_code = ?
        """, (now_full, qr_text))
        action = 'checkout'
        message = '퇴장 처리되었습니다.'

    else:
        action = 'already_completed'
        message = '이미 입장과 퇴장이 모두 처리되었습니다.'

    conn.commit()

    attendee = conn.execute(
        "SELECT * FROM attendees WHERE qr_code = ?",
        (qr_text,)
    ).fetchone()
    conn.close()

    attendee_data = attendee_to_dict(attendee)

    current_time = None
    if action == 'checkin':
        current_time = attendee_data['entry_time']
    elif action == 'checkout':
        current_time = attendee_data['exit_time']

    return jsonify({
        'status': 'success',
        'action': action,
        'message': message,
        'id': attendee_data['id'],
        'seminar_name': attendee_data['seminar_name'],
        'company': attendee_data['company'],
        'name': attendee_data['name'],
        'title': attendee_data['title'],
        'qr_code': attendee_data['qr_code'],
        'qr_filename': attendee_data.get('qr_filename'),
        'raffle_num': attendee_data['raffle_num'],
        'entry_time': attendee_data['entry_time'],
        'exit_time': attendee_data['exit_time'],
        'time': current_time,
        'attendance_status': attendee_data['status'],
        'attendance_status_text': attendee_data['status_text']
    })


@app.route('/api/attendees')
@admin_required
def get_attendees():
    conn = get_db_connection()
    rows = conn.execute("""
        SELECT *
        FROM attendees
        ORDER BY id DESC
    """).fetchall()
    conn.close()

    data = [attendee_to_dict(row) for row in rows]
    return jsonify({'status': 'success', 'data': data})


@app.route('/api/update_attendee/<int:attendee_id>', methods=['POST'])
@admin_required
def update_attendee(attendee_id):
    data = request.get_json(silent=True) or {}

    try:
        seminar_name = str(data.get('seminar_name', '')).strip()
        company = str(data.get('company', '')).strip()
        name = str(data.get('name', '')).strip()
        title = str(data.get('title', '')).strip()
        status = int(data.get('status', 0))
        raffle_num = parse_nullable_int(data.get('raffle_num'))
        entry_time = str(data.get('entry_time', '')).strip() or None
        exit_time = str(data.get('exit_time', '')).strip() or None

        if not name:
            return jsonify({'status': 'error', 'message': '이름은 비워둘 수 없습니다.'}), 400

        if status not in [0, 1, 2]:
            return jsonify({'status': 'error', 'message': '상태값이 올바르지 않습니다.'}), 400

        if status == 0:
            entry_time = None
            exit_time = None
        elif status == 1 and not entry_time:
            entry_time = format_now()
            exit_time = None
        elif status == 2:
            if not entry_time:
                entry_time = format_now()
            if not exit_time:
                exit_time = format_now()

        conn = get_db_connection()
        attendee = conn.execute(
            "SELECT * FROM attendees WHERE id = ?",
            (attendee_id,)
        ).fetchone()

        if not attendee:
            conn.close()
            return jsonify({'status': 'error', 'message': '대상을 찾을 수 없습니다.'}), 404

        old_qr_filename = attendee['qr_filename']
        qr_code = attendee['qr_code']

        new_qr_filename = build_unique_qr_filename(
            QR_FOLDER,
            company,
            name,
            title,
            exclude_filename=old_qr_filename
        )

        new_qr_path = os.path.join(QR_FOLDER, new_qr_filename)
        save_qr_image(qr_code, new_qr_path)

        if old_qr_filename and old_qr_filename != new_qr_filename:
            old_qr_path = os.path.join(QR_FOLDER, old_qr_filename)
            if os.path.exists(old_qr_path):
                os.remove(old_qr_path)

        conn.execute("""
            UPDATE attendees
            SET seminar_name = ?,
                company = ?,
                name = ?,
                title = ?,
                qr_filename = ?,
                status = ?,
                raffle_num = ?,
                entry_time = ?,
                exit_time = ?
            WHERE id = ?
        """, (
            seminar_name,
            company,
            name,
            title,
            new_qr_filename,
            status,
            raffle_num,
            entry_time,
            exit_time,
            attendee_id
        ))
        conn.commit()

        updated = conn.execute(
            "SELECT * FROM attendees WHERE id = ?",
            (attendee_id,)
        ).fetchone()
        conn.close()

        return jsonify({
            'status': 'success',
            'message': '데이터가 수정되었습니다.',
            'data': attendee_to_dict(updated)
        })

    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/reset', methods=['POST'])
@admin_required
def reset_all():
    try:
        with get_db_connection() as conn:
            conn.execute("DELETE FROM attendees")
            conn.execute("DELETE FROM sqlite_sequence WHERE name='attendees'")
            conn.commit()

        if os.path.exists(QR_FOLDER):
            shutil.rmtree(QR_FOLDER)
        os.makedirs(QR_FOLDER, exist_ok=True)

        return jsonify({
            'status': 'success',
            'message': '전체 데이터와 QR 코드 파일이 초기화되었습니다.'
        })
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/export')
@admin_required
def export_excel():
    conn = get_db_connection()
    df = pd.read_sql_query("""
        SELECT
            id AS ID,
            seminar_name AS 행사명,
            company AS 소속,
            name AS 이름,
            title AS 직위,
            qr_code AS QR코드,
            qr_filename AS QR파일명,
            raffle_num AS 추첨번호,
            status AS 상태코드,
            entry_time AS 입장시간,
            exit_time AS 퇴장시간
        FROM attendees
        ORDER BY id ASC
    """, conn)
    conn.close()

    status_map = {
        0: '미입장',
        1: '입장 완료',
        2: '퇴장 완료'
    }
    if not df.empty:
        df['상태'] = df['상태코드'].map(status_map)
        df = df[[
            'ID', '행사명', '소속', '이름', '직위',
            'QR코드', 'QR파일명', '추첨번호',
            '상태코드', '상태', '입장시간', '퇴장시간'
        ]]

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='출석현황')
    output.seek(0)

    return send_file(
        output,
        download_name='출석현황_최종결과.xlsx',
        as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '5000'))
    debug = not IS_FROZEN

    open_browser()
    app.run(
        host='0.0.0.0',
        port=port,
        debug=debug,
        use_reloader=debug
    )
