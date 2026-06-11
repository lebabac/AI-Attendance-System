import threading
from flask import Flask, render_template, Response, request, redirect, url_for, send_file, jsonify
import cv2
import face_recognition
import mysql.connector
import numpy as np
from datetime import datetime
import pickle
import time
import os
from werkzeug.utils import secure_filename
import requests
import pandas as pd
import io
import math
import traceback
from PIL import Image, ImageDraw, ImageFont

# --- CÁC HÀM HỖ TRỢ CHỐNG GIAN LẬN ---
def tinh_khoang_cach(p1, p2):
    return math.sqrt((p1[0] - p2[0])**2 + (p1[1] - p2[1])**2)

def tinh_ty_le_mat(eye):
    try:
        A = tinh_khoang_cach(eye[1], eye[5])
        B = tinh_khoang_cach(eye[2], eye[4])
        C = tinh_khoang_cach(eye[0], eye[3])
        if C == 0: return 0.25 # Tránh lỗi chia cho 0 làm đứng camera
        ear = (A + B) / (2.0 * C)
        return ear
    except:
        return 0.25

NGUONG_CHOP_MAT = 0.23
nguoi_that_dict = {}
app = Flask(__name__)

# ================= 1. CẤU HÌNH HỆ THỐNG =================
TELEGRAM_TOKEN = "YOUR_TOKEN_HERE"
TELEGRAM_CHAT_ID = "6613685287"

latest_greeting = "" 
unknown_counter = 0
last_unknown_alert = 0

# Biến tạm để giữ thông tin người đang đứng trước camera
detected_info = {"id": None, "name": None, "time": 0}
system_mode = "closed" # checkin | checkout | closed

ignored_until = {}

if not os.path.exists("CanhBaoNguoiLa"):
    os.makedirs("CanhBaoNguoiLa")

# ================= 2. KẾT NỐI DB & LOAD DỮ LIỆU =================
conn = mysql.connector.connect(host="localhost", user="root", password="", database="attendance_ai")
cursor = conn.cursor()
def get_db():
    global conn, cursor
    try:
        # Cố gắng ping, nếu rớt mạng thì thử lại 3 lần
        conn.ping(reconnect=True, attempts=3, delay=1)
    except Exception:
        # Nếu MySQL đã chết hẳn (gone away), ép kết nối lại từ đầu
        conn = mysql.connector.connect(host="localhost", user="root", password="", database="attendance_ai")
        cursor = conn.cursor()

# Cập nhật trạng thái hệ thống từ DB khi khởi động
cursor.execute("SELECT current_mode FROM system_settings WHERE id=1")
db_mode = cursor.fetchone()
if db_mode: system_mode = db_mode[0]

print("⚡ Đang load dữ liệu AI...")
try:
    # 1. Nạp trí nhớ khuôn mặt
    with open("encodings.pkl", "rb") as f:
        data = pickle.load(f)
    encodeListKnown = data["encodings"]
    student_ids = data["ids"]
    names = data["names"]
    print(f"🎯 Sẵn sàng nhận diện {len(names)} sinh viên!")

    # 2. KHỞI TẠO BỘ NHỚ LỚP CHO AI
    active_class_filter = ""
    id_to_class = {}
    
    conn_init = mysql.connector.connect(host='localhost', user='root', password='', database='attendance_ai')
    cursor_init = conn_init.cursor()
    cursor_init.execute("SELECT id, class_name FROM students")
    for row in cursor_init.fetchall():
        id_to_class[row[0]] = row[1]
    conn_init.close()
    print("📚 Đã đồng bộ xong danh sách phân lớp cho AI!")

except FileNotFoundError:
    print("❌ LỖI: Chưa có file encodings.pkl. Hãy chạy file train_data.py trước!")
    exit()
except Exception as e:
    print(f"⚠️ Lỗi khởi tạo: {e}")


# --- HÀM GỬI TELEGRAM ĐƯỢC BỔ SUNG ĐẦY ĐỦ ---
def send_telegram_msg(message_text):
    """Hàm gửi tin nhắn văn bản thông báo điểm danh qua Telegram"""
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        data = {"chat_id": TELEGRAM_CHAT_ID, "text": message_text}
        requests.post(url, data=data, timeout=5)
    except Exception as e:
        print(f"⚠️ Lỗi không gửi được tin nhắn Telegram: {e}")

def send_telegram_with_photo(message_text, image_path):
   
    print(f"🔄 Đang gửi ảnh {image_path} lên Telegram...")
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
        data = {"chat_id": TELEGRAM_CHAT_ID, "caption": message_text}
        
        # Mở bức ảnh vừa chụp lên và bắn đi
        with open(image_path, "rb") as image_file:
            files = {"photo": image_file}
            response = requests.post(url, data=data, files=files, timeout=10)
            
        if response.status_code == 200:
            print("✅ Đã gửi cảnh báo kèm ảnh Telegram thành công!")
        else:
            print(f"❌ Telegram từ chối gửi. Mã lỗi: {response.text}")
            
    except Exception as e:
        print(f"❌ Lỗi sập hàm Telegram: {e}")

# ================= 3. LUỒNG CAMERA AI CỐT LÕI =================
current_frame = None  
ai_results = []       
ai_is_thinking = False 

def ai_brain_thread():
    """Luồng 2: Não AI chỉ tập trung suy nghĩ, không bị treo bởi mạng"""
    global current_frame, ai_results, ai_is_thinking, unknown_counter, detected_info
    global active_class_filter, id_to_class, last_unknown_alert 
    
    while True:
        if current_frame is not None and not ai_is_thinking:
            ai_is_thinking = True 
            frame_to_process = current_frame.copy() 
            
            try:
                small = cv2.resize(frame_to_process, (0,0), fx=0.5, fy=0.5)
                rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
                locations = face_recognition.face_locations(rgb)
                
                temp_results = []
                
                if len(locations) > 0:
                    encodes = face_recognition.face_encodings(rgb, locations)
                    
                    for i, encodeFace in enumerate(encodes):
                        valid_indices = []
                        for idx, s_id in enumerate(student_ids):
                            if not active_class_filter or id_to_class.get(s_id) == active_class_filter:
                                valid_indices.append(idx)
                        
                        if len(valid_indices) > 0:
                            valid_encodes = [encodeListKnown[v_idx] for v_idx in valid_indices]
                            face_dist = face_recognition.face_distance(valid_encodes, encodeFace)
                            match_idx_in_valid = np.argmin(face_dist)
                            
                            if face_dist[match_idx_in_valid] < 0.48:
                                real_index = valid_indices[match_idx_in_valid]
                                name = names[real_index]
                                s_id = student_ids[real_index]
                                
                                if name not in nguoi_that_dict:
                                    nguoi_that_dict[name] = False 
                                
                                if not nguoi_that_dict[name]:
                                    loc = [locations[i]]
                                    landmark = face_recognition.face_landmarks(rgb, loc)
                                    if len(landmark) > 0:
                                        left_eye = landmark[0]['left_eye']
                                        right_eye = landmark[0]['right_eye']
                                        ear_tb = (tinh_ty_le_mat(left_eye) + tinh_ty_le_mat(right_eye)) / 2.0
                                        
                                        if ear_tb < NGUONG_CHOP_MAT:
                                            nguoi_that_dict[name] = True
                                
                                if nguoi_that_dict[name]:
                                    temp_results.append((locations[i], f"{name}", (0, 255, 0))) # Hiện tên tiếng Việt
                                    if system_mode != 'closed':
                                        detected_info["id"] = s_id
                                        detected_info["name"] = name
                                        detected_info["time"] = time.time()
                                else:
                                    temp_results.append((locations[i], f"{name} (Vui lòng chớp mắt!)", (0, 200, 255)))
                                    
                                unknown_counter = 0 
                                
                            else:
                                temp_results.append((locations[i], "NGƯỜI LẠ", (0, 0, 255)))
                                unknown_counter += 1
                                if unknown_counter >= 3:
                                    if time.time() - last_unknown_alert > 15:
                                        file_path = f"CanhBaoNguoiLa/LaMat_{datetime.now().strftime('%H%M%S')}.jpg"
                                        cv2.imwrite(file_path, frame_to_process)
                                        # CHẠY NGẦM VIỆC GỬI TELEGRAM ĐỂ AI KHÔNG BỊ TREO
                                        threading.Thread(target=send_telegram_with_photo, args=("⚠️ CẢNH BÁO: Phát hiện người lạ!", file_path), daemon=True).start()
                                        last_unknown_alert = time.time()
                                    unknown_counter = 0
                        else:
                            temp_results.append((locations[i], "NGƯỜI LẠ", (0, 0, 255)))
                            unknown_counter += 1
                            if unknown_counter >= 3:
                                if time.time() - last_unknown_alert > 15:
                                    file_path = f"CanhBaoNguoiLa/LaMat_{datetime.now().strftime('%H%M%S')}.jpg"
                                    cv2.imwrite(file_path, frame_to_process)
                                    threading.Thread(target=send_telegram_with_photo, args=("⚠️ CẢNH BÁO: Phát hiện người lạ!", file_path), daemon=True).start()
                                    last_unknown_alert = time.time()
                                unknown_counter = 0
                                
                    ai_results = temp_results 
                else:
                    ai_results = []
                    unknown_counter = 0
                    
            except Exception as e:
                print(f"❌ LỖI AI: {e}") # Báo lỗi ra màn hình đen nếu có sự cố
            
            ai_is_thinking = False
            
        time.sleep(0.03)

threading.Thread(target=ai_brain_thread, daemon=True).start()

# ================= 4. LUỒNG CAMERA  =================
def generate_frames():
    global current_frame, ai_results
    cap = cv2.VideoCapture(0)
    
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    
    # Load Font tiếng Việt an toàn
    try:
        font = ImageFont.truetype("arial.ttf", 26)
    except:
        font = ImageFont.load_default()
    
    while True:
        success, frame = cap.read()
        if not success: break
        
        current_frame = frame.copy()
        results_to_draw = ai_results.copy() # Tránh xung đột luồng
        
        if len(results_to_draw) > 0:
            # Chuyển ảnh sang dạng PIL để vẽ chữ và khung nét căng
            img_pil = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            draw = ImageDraw.Draw(img_pil)
            
            for (top, right, bottom, left), text, color in results_to_draw:
                top *= 2; right *= 2; bottom *= 2; left *= 2
                rgb_color = (color[2], color[1], color[0]) 
                
                # Vẽ khung và viết chữ bằng PIL
                draw.rectangle([(left, top), (right, bottom)], outline=rgb_color, width=2)
                draw.text((left, top - 32), text, font=font, fill=rgb_color)
                
            # Đổi lại thành chuẩn OpenCV
            frame = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)

        _, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')

@app.route('/set_mode/<mode>')
def set_mode(mode):
    global system_mode
    system_mode = mode
    get_db()
    cursor.execute("UPDATE system_settings SET current_mode=%s WHERE id=1", (mode,))
    conn.commit()
    return redirect(url_for('index'))

@app.route('/check_detection')
def check_detection():
    global ignored_until
    if system_mode != 'closed' and time.time() - detected_info["time"] < 3:
        s_id = detected_info.get("id")
        
        if s_id:
            if s_id in ignored_until and time.time() < ignored_until[s_id]:
                return jsonify({"id": None})
                
            today = datetime.now().date()
            get_db()
            cursor.execute("SELECT checkin, checkout FROM attendance WHERE student_id=%s AND DATE(checkin)=%s", (s_id, today))
            result = cursor.fetchone()
            
            if system_mode == 'checkin' and result is not None:
                return jsonify({"id": None})
                
            if system_mode == 'checkout' and (result is None or result[1] is not None):
                return jsonify({"id": None})
                
            return jsonify({"id": s_id, "name": detected_info["name"], "mode": system_mode})
            
    return jsonify({"id": None})

@app.route('/cancel_detection', methods=['POST'])
def cancel_detection():
    global detected_info, ignored_until
    s_id = detected_info.get("id")
    if s_id:
        ignored_until[s_id] = time.time() + 15 
        
    detected_info = {"id": None, "name": None, "time": 0}
    return jsonify({"status": "cleared"})

@app.route('/add_faces', methods=['GET', 'POST'])
def add_faces():
    conn_local = mysql.connector.connect(host='localhost', user='root', password='', database='attendance_ai')
    cursor_local = conn_local.cursor()
    message = ""
    msg_type = ""

    if request.method == 'POST':
        student_id = request.form['student_id']
        files = request.files.getlist('files')
        cursor_local.execute("SELECT id, name FROM students WHERE id = %s", (student_id,))
        sv_info = cursor_local.fetchone()
        if sv_info:
            folder_name = f"{sv_info[0]}_{sv_info[1]}".replace(" ", "_")
            save_path = os.path.join("images", folder_name)
            if not os.path.exists(save_path): os.makedirs(save_path)
            
            count = 0
            for file in files:
                if file.filename != '':
                    filename = secure_filename(file.filename)
                    file.save(os.path.join(save_path, filename))
                    count += 1
            if count > 0:
                db_path = save_path.replace("\\", "/") 
                cursor_local.execute("UPDATE students SET image_path = %s WHERE id = %s", (db_path, student_id))
                conn_local.commit()
                message = f"✅ Đã tải {count} ảnh cho: {sv_info[1]}!"
                msg_type = "success"

    cursor_local.execute("SELECT DISTINCT class_name FROM students WHERE class_name IS NOT NULL")
    all_classes = [row[0] for row in cursor_local.fetchall()]

    selected_class = request.args.get('class_filter', '')

    if selected_class:
        cursor_local.execute("SELECT id, name, image_path, class_name FROM students WHERE class_name = %s", (selected_class,))
    else:
        cursor_local.execute("SELECT id, name, image_path, class_name FROM students") 
    
    students = cursor_local.fetchall()
    conn_local.close()
    
    return render_template('add_faces.html', 
                           students=students, 
                           classes=all_classes, 
                           selected_class=selected_class,
                           message=message, 
                           msg_type=msg_type)

@app.route('/confirm_attendance', methods=['POST'])
def confirm_attendance():
    global detected_info, latest_greeting
    s_id = request.json.get('id')
    name = request.json.get('name')
    
    if s_id and system_mode != 'closed':
        now = datetime.now()
        today = now.date()
        get_db()
        
        if system_mode == 'checkin':
            cursor.execute("INSERT INTO attendance (student_id, checkin, status) VALUES (%s, %s, 'PRESENT')", (s_id, now))
            latest_greeting = f"Đã check in cho {name}"
            send_telegram_msg(f"🟢 CHECK-IN: {name} vào lớp lúc {now.strftime('%H:%M')}")
            
        elif system_mode == 'checkout':
            cursor.execute("UPDATE attendance SET checkout=%s WHERE student_id=%s AND DATE(checkin)=%s AND checkout IS NULL", (now, s_id, today))
            latest_greeting = f"Tạm biệt {name}"
            send_telegram_msg(f"🔴 CHECK-OUT: {name} ra về lúc {now.strftime('%H:%M')}")
            
        conn.commit()
        detected_info = {"id": None, "name": None, "time": 0} 
        return jsonify({"status": "success"})
    return jsonify({"status": "error"})

@app.route('/import_students', methods=['POST'])
def import_students():
    if 'file' not in request.files:
        return redirect(request.url)
    
    file = request.files['file']
    if file.filename == '':
        return redirect(request.url)

    if file:
        try:
            df = pd.read_excel(file)
            get_db() 
            
            for index, row in df.iterrows():
                s_id = str(row['ma_sv'])
                name = str(row['ho_ten'])
                
                query = "INSERT INTO students (id, name) VALUES (%s, %s) ON DUPLICATE KEY UPDATE name=%s"
                cursor.execute(query, (s_id, name, name))
            
            conn.commit()
            print(f"✅ Đã nhập thành công {len(df)} sinh viên!")
        except Exception as e:
            print(f"❌ Lỗi khi nhập file: {e}")
            
    return redirect(url_for('index'))

@app.route('/')
def index():
    global active_class_filter
    today = datetime.now().date()
    get_db()
    
    cursor.execute("SELECT DISTINCT class_name FROM students WHERE class_name IS NOT NULL")
    all_classes = [row[0] for row in cursor.fetchall()]
    
    selected_class = request.args.get('class_filter', '')
    active_class_filter = selected_class
    
    if selected_class:
        cursor.execute("SELECT COUNT(*) FROM students WHERE class_name = %s", (selected_class,))
        total_students = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM attendance a JOIN students s ON a.student_id = s.id WHERE DATE(a.checkin)=%s AND (a.status IS NULL OR a.status != 'LEAVE') AND s.class_name = %s", (today, selected_class))
        total_checkin = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM attendance a JOIN students s ON a.student_id = s.id WHERE DATE(a.checkin)=%s AND a.checkout IS NOT NULL AND s.class_name = %s", (today, selected_class))
        total_checkout = cursor.fetchone()[0]
        
        cursor.execute("SELECT s.name FROM attendance a JOIN students s ON a.student_id = s.id WHERE DATE(a.checkin)=%s AND a.status = 'LEAVE' AND s.class_name = %s", (today, selected_class))
        list_leave = [row[0] for row in cursor.fetchall()]
        
        cursor.execute("SELECT name FROM students WHERE class_name = %s AND id NOT IN (SELECT student_id FROM attendance WHERE DATE(checkin)=%s)", (selected_class, today))
        list_absent = [row[0] for row in cursor.fetchall()]
        
        cursor.execute("SELECT s.name FROM attendance a JOIN students s ON a.student_id = s.id WHERE DATE(a.checkin)=%s AND a.checkout IS NULL AND (a.status IS NULL OR a.status != 'LEAVE') AND s.class_name = %s", (today, selected_class))
        list_not_checkout = [row[0] for row in cursor.fetchall()]
        
        cursor.execute("SELECT id, name FROM students WHERE class_name = %s", (selected_class,))
        all_students = cursor.fetchall()

        cursor.execute("""
            SELECT s.name, a.checkin, a.checkout, a.status, s.class_name 
            FROM attendance a 
            JOIN students s ON a.student_id = s.id 
            WHERE DATE(a.checkin)=%s AND s.class_name = %s
            ORDER BY a.checkin DESC
        """, (today, selected_class))
        
    else:
        cursor.execute("SELECT COUNT(*) FROM students")
        total_students = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM attendance WHERE DATE(checkin)=%s AND (status IS NULL OR status != 'LEAVE')", (today,))
        total_checkin = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM attendance WHERE DATE(checkin)=%s AND checkout IS NOT NULL", (today,))
        total_checkout = cursor.fetchone()[0]
        
        cursor.execute("SELECT s.name FROM attendance a JOIN students s ON a.student_id = s.id WHERE DATE(a.checkin)=%s AND a.status = 'LEAVE'", (today,))
        list_leave = [row[0] for row in cursor.fetchall()]
        
        cursor.execute("SELECT name FROM students WHERE id NOT IN (SELECT student_id FROM attendance WHERE DATE(checkin)=%s)", (today,))
        list_absent = [row[0] for row in cursor.fetchall()]
        
        cursor.execute("SELECT s.name FROM attendance a JOIN students s ON a.student_id = s.id WHERE DATE(a.checkin)=%s AND a.checkout IS NULL AND (a.status IS NULL OR a.status != 'LEAVE')", (today,))
        list_not_checkout = [row[0] for row in cursor.fetchall()]
        
        cursor.execute("SELECT id, name FROM students")
        all_students = cursor.fetchall()

        cursor.execute("""
            SELECT s.name, a.checkin, a.checkout, a.status, s.class_name 
            FROM attendance a 
            JOIN students s ON a.student_id = s.id 
            WHERE DATE(a.checkin)=%s 
            ORDER BY a.checkin DESC
        """, (today,))

    attendance_log = []
    for row in cursor.fetchall():
        attendance_log.append({
            "name": row[0],
            "checkin": row[1].strftime('%H:%M:%S') if row[1] else "---",
            "checkout": row[2].strftime('%H:%M:%S') if row[2] else "---",
            "status": "Nghỉ Phép" if row[3] == 'LEAVE' else "Có Mặt",
            "class_name": row[4] if row[4] else "---"
        })

    return render_template('index.html', datetime=datetime, system_mode=system_mode,
                           total_students=total_students, total_checkin=total_checkin, total_checkout=total_checkout,
                           list_leave=list_leave, list_absent=list_absent, list_not_checkout=list_not_checkout, 
                           all_students=all_students, attendance_log=attendance_log,
                           classes=all_classes, selected_class=selected_class) 

@app.route('/export_excel')
def export_excel():
    try:
        selected_class = request.args.get('class_name', '')
        
        conn_local = mysql.connector.connect(host='localhost', user='root', password='', database='attendance_ai')
        cursor_local = conn_local.cursor()
        
        if selected_class:
            # LÁCH LUẬT: Dùng f-string nhét thẳng tên lớp vào SQL, né hoàn toàn lỗi biến %s
            query = f"""
                SELECT s.id, s.name, s.class_name,
                       DATE_FORMAT(a.checkin, '%d/%m/%Y'),
                       DATE_FORMAT(a.checkin, '%H:%i:%s'),
                       DATE_FORMAT(a.checkout, '%H:%i:%s'),
                       a.status
                FROM students s
                JOIN attendance a ON s.id = a.student_id
                WHERE s.class_name = '{selected_class}'
                ORDER BY a.checkin DESC
            """
            cursor_local.execute(query)
            ten_file = f"BaoCao_Lop_{selected_class}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        else:
            query = """
                SELECT s.id, s.name, s.class_name,
                       DATE_FORMAT(a.checkin, '%d/%m/%Y'),
                       DATE_FORMAT(a.checkin, '%H:%i:%s'),
                       DATE_FORMAT(a.checkout, '%H:%i:%s'),
                       a.status
                FROM students s
                JOIN attendance a ON s.id = a.student_id
                ORDER BY a.checkin DESC
            """
            cursor_local.execute(query)
            ten_file = f"BaoCao_TongHop_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"

        rows = cursor_local.fetchall()
        columns = ['MSSV', 'Họ và Tên', 'Lớp', 'Ngày Điểm Danh', 'Giờ Vào', 'Giờ Ra', 'Trạng Thái']
        cursor_local.close()
        conn_local.close()

        if not rows:
            return "⚠️ Chưa có dữ liệu điểm danh nào để xuất!"

        # Tạo file Excel
        df = pd.DataFrame(rows, columns=columns)
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False, sheet_name='LichSuDiemDanh')
        output.seek(0)
        
        return send_file(output, download_name=ten_file, as_attachment=True)

    except Exception as e:
        print(f"Lỗi xuất Excel: {e}")
        return f"❌ Có lỗi xảy ra khi xuất Excel: {e}"
# --- TÍNH NĂNG: THÊM 1 SINH VIÊN THỦ CÔNG ---
@app.route('/add_student', methods=['POST'])
def add_student():
    s_id = request.form.get('student_id')
    name = request.form.get('name')
    class_name = request.form.get('class_name')

    if s_id and name:
        try:
            get_db() # Gọi hàm an toàn để đảm bảo kết nối không bị đứt
            # Dùng lệnh ON DUPLICATE KEY UPDATE: Nếu trùng mã SV thì cập nhật tên và lớp mới
            query = "INSERT INTO students (id, name, class_name) VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE name=%s, class_name=%s"
            cursor.execute(query, (s_id, name, class_name, name, class_name))
            conn.commit()
            print(f"✅ Đã thêm/cập nhật sinh viên: {name} ({s_id})")
        except Exception as e:
            print(f"❌ Lỗi khi thêm sinh viên thủ công: {e}")
            
    return redirect(url_for('index'))
@app.route('/mark_leave', methods=['POST'])
def mark_leave():
    student_id = request.form.get('student_id')
    get_db()
    
    # Kiểm tra xem sinh viên đã điểm danh Có mặt chưa trước khi đánh Nghỉ phép
    cursor.execute("SELECT id FROM attendance WHERE student_id=%s AND DATE(checkin)=CURDATE() AND status='PRESENT'", (student_id,))
    if cursor.fetchone():
        return "⚠️ Sinh viên đã điểm danh Có mặt hôm nay, không thể đánh Nghỉ phép!", 400
        
    cursor.execute("INSERT INTO attendance (student_id, checkin, status) VALUES (%s, %s, 'LEAVE')", (student_id, datetime.now()))
    conn.commit()
    return redirect(url_for('index'))

@app.route('/get_audio')
def get_audio():
    global latest_greeting
    if latest_greeting != "":
        text = latest_greeting
        latest_greeting = "" 
        return jsonify({"message": text})
    return jsonify({"message": ""})

@app.route('/video')
def video():
    return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

if __name__ == "__main__":
    app.run(debug=True, port=5000)