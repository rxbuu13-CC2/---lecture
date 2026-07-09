import os
import sqlite3
import json
import time
import pandas as pd
from flask import Flask, request, jsonify, render_template, redirect, url_for, session
from docx import Document

app = Flask(__name__)
app.secret_key = 'super_secret_key_for_exam_system'
DB_FILE = 'exam_database.db'

def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS system_state (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS students (
            codename TEXT,
            id_last3 TEXT,
            PRIMARY KEY (codename, id_last3)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question_text TEXT,
            choices_json TEXT,
            correct_answer TEXT,
            explanation TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS submissions (
            codename TEXT PRIMARY KEY,
            score INTEGER,
            answers_json TEXT,
            mistakes_json TEXT,
            timestamp REAL
        )
    ''')
    cursor.execute("INSERT OR IGNORE INTO system_state (key, value) VALUES ('status', 'waiting')")
    cursor.execute("INSERT OR IGNORE INTO system_state (key, value) VALUES ('start_time', '0')")
    conn.commit()
    conn.close()

def parse_docx(file_path):
    doc = Document(file_path)
    questions = []
    current_q = None
    
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
            
        if text.startswith("ข้อ") or (text[0].isdigit() and ("." in text[:4] or ")" in text[:4])):
            if current_q:
                questions.append(current_q)
            current_q = {"question": text, "choices": [], "answer": "", "reason": ""}
        elif text.startswith(("ก)", "ข)", "ค)", "ง)", "ก.", "ข.", "ค.", "ง.")):
            if current_q:
                current_q["choices"].append(text)
        elif text.startswith("เฉลย:"):
            if current_q:
                ans_char = text.replace("เฉลย:", "").strip()
                if ans_char:
                    current_q["answer"] = ans_char[0]
        elif text.startswith("เหตุผล:"):
            if current_q:
                current_q["reason"] = text.replace("เหตุผล:", "").strip()
                
    if current_q:
        questions.append(current_q)
        
    return questions

@app.route('/')
def index():
    if 'codename' in session:
        return render_template('exam.html', codename=session['codename'])
    return render_template('login.html')

@app.route('/login', methods=['POST'])
def login():
    data = request.json
    codename = data.get('codename', '').strip()
    id_last3 = data.get('id_last3', '').strip()
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM students WHERE codename = ? AND id_last3 = ?", (codename, id_last3))
    student = cursor.fetchone()
    conn.close()
    
    if student:
        session['codename'] = codename
        return jsonify({"success": True})
    else:
        return jsonify({"success": False, "message": "ไม่พบข้อมูล Codename หรือรหัสนิสิตนี้ในระบบ"}), 401

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

@app.route('/api/exam_status', methods=['GET'])
def exam_status():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM system_state WHERE key = 'status'")
    status = cursor.fetchone()['value']
    cursor.execute("SELECT value FROM system_state WHERE key = 'start_time'")
    start_time = float(cursor.fetchone()['value'])
    conn.close()
    
    server_time = time.time()
    elapsed = server_time - start_time if start_time > 0 else 0
    time_left = max(0, 10800 - elapsed)
    
    return jsonify({
        "status": status,
        "time_left": int(time_left),
        "server_time": server_time
    })

@app.route('/api/get_questions', methods=['GET'])
def get_questions():
    if 'codename' not in session:
        return jsonify({"error": "Unauthorized"}), 401
        
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, question_text, choices_json FROM questions")
    rows = cursor.fetchall()
    conn.close()
    
    questions = []
    for r in rows:
        questions.append({
            "id": r['id'],
            "question_text": r['question_text'],
            "choices": json.loads(r['choices_json'])
        })
    return jsonify({"questions": questions})

@app.route('/api/submit_exam', methods=['POST'])
def submit_exam():
    if 'codename' not in session:
        return jsonify({"error": "Unauthorized"}), 401
        
    codename = session['codename']
    user_answers = request.json.get('answers', {})
    
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("SELECT * FROM submissions WHERE codename = ?", (codename,))
    if cursor.fetchone():
        conn.close()
        return jsonify({"success": False, "message": "คุณได้ส่งข้อสอบไปแล้ว"}), 400
        
    cursor.execute("SELECT id, question_text, correct_answer, explanation FROM questions")
    all_questions = cursor.fetchall()
    
    score = 0
    mistakes = []
    
    for q in all_questions:
        q_id = str(q['id'])
        correct = q['correct_answer']
        user_ans = user_answers.get(q_id, "").strip()
        
        if user_ans == correct:
            score += 1
        else:
            mistakes.append({
                "id": q['id'],
                "question_text": q['question_text'],
                "user_answer": user_ans if user_ans else "ไม่ได้ตอบ",
                "correct_answer": correct,
                "explanation": q['explanation']
            })
            
    cursor.execute('''
        INSERT INTO submissions (codename, score, answers_json, mistakes_json, timestamp)
        VALUES (?, ?, ?, ?, ?)
    ''', (codename, score, json.dumps(user_answers), json.dumps(mistakes), time.time()))
    conn.commit()
    conn.close()
    
    return jsonify({"success": True, "score": score, "total": len(all_questions)})

@app.route('/api/results', methods=['GET'])
def get_results():
    if 'codename' not in session:
        return jsonify({"error": "Unauthorized"}), 401
    codename = session['codename']
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT score, mistakes_json FROM submissions WHERE codename = ?", (codename,))
    row = cursor.fetchone()
    
    cursor.execute("SELECT COUNT(*) as total FROM questions")
    total_q = cursor.fetchone()['total']
    conn.close()
    
    if not row:
        return jsonify({"submitted": False})
        
    return jsonify({
        "submitted": True,
        "score": row['score'],
        "total": total_q,
        "mistakes": json.loads(row['mistakes_json'])
    })

# --- ADMIN ROUTES ---
@app.route('/admin')
def admin_panel():
    return render_template('admin.html')

@app.route('/admin/api/status', methods=['GET'])
def admin_status():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM system_state WHERE key = 'status'")
    status = cursor.fetchone()['value']
    cursor.execute("SELECT COUNT(*) FROM questions")
    q_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM students")
    s_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM submissions")
    sub_count = cursor.fetchone()[0]
    
    cursor.execute("SELECT codename, score FROM submissions")
    scores = [dict(r) for r in cursor.fetchall()]
    conn.close()
    
    return jsonify({
        "status": status,
        "question_count": q_count,
        "student_count": s_count,
        "submission_count": sub_count,
        "scores": scores
    })

@app.route('/admin/api/upload_docx', methods=['POST'])
def admin_upload_docx():
    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "No selected file"}), 400
        
    file_path = 'uploaded_exam.docx'
    file.save(file_path)
    
    try:
        parsed_questions = parse_docx(file_path)
        if not parsed_questions:
            return jsonify({"error": "ไม่สามารถอ่านข้อสอบได้ กรุณาตรวจสอบรูปแบบไฟล์ Word"}), 400
            
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM questions")
        for q in parsed_questions:
            cursor.execute('''
                INSERT INTO questions (question_text, choices_json, correct_answer, explanation)
                VALUES (?, ?, ?, ?)
            ''', (q['question'], json.dumps(q['choices']), q['answer'], q['reason']))
        conn.commit()
        conn.close()
        return jsonify({"success": True, "count": len(parsed_questions)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/admin/api/upload_students', methods=['POST'])
def admin_upload_students():
    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "No selected file"}), 400
        
    try:
        if file.filename.endswith('.csv'):
            df = pd.read_csv(file)
        elif file.filename.endswith(('.xls', '.xlsx')):
            df = pd.read_excel(file)
        else:
            return jsonify({"error": "โปรดอัปโหลดไฟล์นามสกุล .csv หรือ .xlsx เท่านั้น"}), 400
            
        # ค้นหาชื่อคอลัมน์แบบยืดหยุ่น (Case Insensitive)
        id_col = None
        codename_col = None
        for col in df.columns:
            col_str = str(col).lower()
            if 'รหัสนิสิต' in col_str:
                id_col = col
            if 'codename' in col_str:
                codename_col = col
                
        if not id_col or not codename_col:
            return jsonify({"error": "ไม่พบคอลัมน์ที่มีคำว่า 'รหัสนิสิต' และ 'codenames' ในไฟล์ของคุณ"}), 400
            
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM students")
        
        count = 0
        for index, row in df.iterrows():
            student_id = str(row[id_col]).strip()
            codename = str(row[codename_col]).strip()
            
            if pd.isna(row[id_col]) or pd.isna(row[codename_col]) or codename == 'nan' or student_id == 'nan':
                continue
                
            # กรณีแปลงจาก Excel แล้วรหัสนิสิตติดทศนิยม .0
            if student_id.endswith('.0'):
                student_id = student_id[:-2]
                
            # ตัดเอาแค่ 3 ตัวท้าย
            id_last3 = student_id[-3:] if len(student_id) >= 3 else student_id
            
            if codename and id_last3:
                cursor.execute("INSERT OR IGNORE INTO students (codename, id_last3) VALUES (?, ?)", (codename, id_last3))
                count += 1
                
        conn.commit()
        conn.close()
        return jsonify({"success": True, "count": count})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/admin/api/action', methods=['POST'])
def admin_action():
    action = request.json.get('action')
    conn = get_db()
    cursor = conn.cursor()
    
    if action == 'start':
        cursor.execute("UPDATE system_state SET value = 'started' WHERE key = 'status'")
        cursor.execute("UPDATE system_state SET value = ? WHERE key = 'start_time'", (str(time.time()),))
    elif action == 'stop':
        cursor.execute("UPDATE system_state SET value = 'finished' WHERE key = 'status'")
    elif action == 'reset':
        cursor.execute("UPDATE system_state SET value = 'waiting' WHERE key = 'status'")
        cursor.execute("UPDATE system_state SET value = '0' WHERE key = 'start_time'")
        cursor.execute("DELETE FROM submissions")
        
    conn.commit()
    conn.close()
    return jsonify({"success": True})

if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0', port=5000, debug=True)
