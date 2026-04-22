import pandas as pd
import qrcode
import glob
import os
import sys
import sqlite3

# 1. 엑셀 로드
files = glob.glob('*.xlsx')
if not files:
    print("❌ 폴더에 엑셀 파일이 없습니다."); sys.exit()

# 2. 세미나 구분 입력 (예: test, test10)
seminar_name = input("이번 세미나의 고유 이름을 입력하세요: ").strip()
if not seminar_name: 
    print("❌ 이름을 입력해야 합니다."); sys.exit()

df = pd.read_excel(files[0])
os.makedirs('QR_Tickets', exist_ok=True)

conn = sqlite3.connect('seminar.db')
cursor = conn.cursor()

# 비즈니스용 DB 설계: 소속(company)과 이름(name) 분리
cursor.execute("""
    CREATE TABLE IF NOT EXISTS attendees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        seminar_name TEXT,
        company TEXT,
        name TEXT,
        qr_code TEXT UNIQUE,
        status INTEGER DEFAULT 0,
        entry_time TEXT,
        exit_time TEXT
    )
""")

print(f"🔍 [{seminar_name}] 데이터 동기화 중...")

for _, row in df.iterrows():
    c_val = str(row['업체명']).strip()
    n_val = str(row['이름']).strip()
    uid = f"{c_val}_{n_val}" # 소속_이름 조합의 고유 ID
    
    # QR 이미지 생성
    qrcode.make(uid).save(f"QR_Tickets/{uid}_티켓.png")
    
    try:
        cursor.execute("""
            INSERT INTO attendees (seminar_name, company, name, qr_code) 
            VALUES (?, ?, ?, ?)
        """, (seminar_name, c_val, n_val, uid))
    except sqlite3.IntegrityError:
        pass # 이미 있는 데이터는 유지

conn.commit()
conn.close()
print(f"✨ [{seminar_name}] 세팅 완료! 이제 app.py를 실행하세요.")