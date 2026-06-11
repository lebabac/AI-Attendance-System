import os
import cv2
import face_recognition
import pickle
import mysql.connector

print("🔄 Đang kết nối Database...")
# Nhớ kiểm tra lại password nếu máy bạn có đặt mật khẩu MySQL nhé
conn = mysql.connector.connect(host='localhost', user='root', password='', database='attendance_ai')
cursor = conn.cursor()

# Lấy danh sách sinh viên
cursor.execute("SELECT id, name, image_path FROM students")
students = cursor.fetchall()
print(f"📦 Tìm thấy {len(students)} sinh viên. Bắt đầu trích xuất đặc trưng...")

known_face_encodings = []
known_face_names = []
known_face_ids = []

for sv in students:
    sv_id = sv[0]
    sv_name = sv[1]
    path = sv[2]

    # 1. CHỐT CHẶN NULL: Bỏ qua nếu sinh viên chưa có ảnh
    if path is None:
        continue

    # 2. Kiểm tra đường dẫn có tồn tại thật trên máy không
    if not os.path.exists(path):
        print(f"⚠️ Bỏ qua {sv_name}: Không tìm thấy đường dẫn {path}")
        continue

    try:
        # 3. TRƯỜNG HỢP MỚI: Nếu đường dẫn là THƯ MỤC (Nhiều ảnh từ Web up lên)
        if os.path.isdir(path):
            has_face = False
            # Lặp qua từng ảnh trong thư mục
            for file_name in os.listdir(path):
                # Chỉ lấy các file là ảnh
                if file_name.lower().endswith(('.png', '.jpg', '.jpeg')):
                    img_path = os.path.join(path, file_name)
                    image = face_recognition.load_image_file(img_path)
                    encodings = face_recognition.face_encodings(image)
                    
                    if len(encodings) > 0:
                        known_face_encodings.append(encodings[0])
                        known_face_names.append(sv_name)
                        known_face_ids.append(sv_id)
                        has_face = True
            
            if has_face:
                print(f"✅ Đã mã hóa xong thư mục: {sv_name}")
            else:
                print(f"❌ Lỗi {sv_name}: Không tìm thấy khuôn mặt nào trong thư mục!")

        # 4. TRƯỜNG HỢP CŨ: Nếu đường dẫn là FILE ẢNH (1 ảnh duy nhất như Bac.jpg)
        else:
            image = face_recognition.load_image_file(path)
            encodings = face_recognition.face_encodings(image)
            
            if len(encodings) > 0:
                known_face_encodings.append(encodings[0])
                known_face_names.append(sv_name)
                known_face_ids.append(sv_id)
                print(f"✅ Đã mã hóa (ảnh lẻ): {sv_name}")
            else:
                print(f"❌ Lỗi {sv_name}: Không tìm thấy khuôn mặt trong ảnh!")

    except Exception as e:
        print(f"❌ Lỗi xử lý {sv_name}: {e}")

# Lưu toàn bộ kiến thức AI đã học vào não (file pkl)
print("------------------------------------------")
print("💾 Đang lưu dữ liệu nhận diện vào file encodings.pkl...")
data = {"encodings": known_face_encodings, "names": known_face_names, "ids": known_face_ids}
with open("encodings.pkl", "wb") as f:
    pickle.dump(data, f)

print("🎉 HOÀN TẤT HUẤN LUYỆN AI!")
conn.close()