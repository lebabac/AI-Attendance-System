import pandas as pd
import mysql.connector
from datetime import datetime
import os

def xuat_file_excel():
    print("🔄 Đang kết xuất dữ liệu từ Database...")
    try:
        # 1. Kết nối Database
        conn = mysql.connector.connect(
            host='localhost', 
            user='root', 
            password='', 
            database='attendance_ai'
        )

        # 2. Câu lệnh SQL lấy dữ liệu
        # ⚠️ LƯU Ý QUAN TRỌNG: 
        # - Mình đang giả sử bảng điểm danh của bạn tên là 'attendance'
        # - Bảng này có cột 'student_id', 'time' (giờ), và 'date' (ngày).
        # 👉 NẾU BẢNG CỦA BẠN TÊN KHÁC, HÃY SỬA LẠI ĐOẠN SQL NÀY NHÉ!
        query = """
            SELECT 
                s.id AS 'MSSV', 
                s.name AS 'Họ và Tên', 
                a.date AS 'Ngày Điểm Danh',
                a.time AS 'Giờ Điểm Danh'
            FROM students s
            JOIN attendance a ON s.id = a.student_id
            ORDER BY a.date DESC, a.time DESC
        """

        # 3. Đọc dữ liệu SQL thẳng vào bảng của Pandas (cực nhanh)
        df = pd.read_sql(query, conn)

        # Kiểm tra xem có dữ liệu không
        if df.empty:
            print("⚠️ Cảnh báo: Chưa có ai điểm danh, không có dữ liệu để xuất!")
            return

        # 4. Tạo tên file Excel có đính kèm ngày giờ xuất báo cáo
        # VD: BaoCaoDiemDanh_20260429_123000.xlsx
        thoi_gian_thuc = datetime.now().strftime('%Y%m%d_%H%M%S')
        ten_file = f"BaoCaoDiemDanh_{thoi_gian_thuc}.xlsx"

        # 5. Xuất ra file Excel
        df.to_excel(ten_file, index=False, engine='openpyxl')
        
        print("------------------------------------------------")
        print(f"🎉 THÀNH CÔNG! Đã xuất file: {ten_file}")
        print(f"📍 File được lưu tại: {os.path.abspath(ten_file)}")
        print("------------------------------------------------")

    except Exception as e:
        print(f"❌ Lỗi trong quá trình xuất Excel: {e}")
        
    finally:
        # Nhớ đóng kết nối DB cho an toàn
        if 'conn' in locals() and conn.is_connected():
            conn.close()

if __name__ == "__main__":
    xuat_file_excel()