import json
import csv
import re
import sys
import os
from datetime import datetime, timedelta

try:
    import pandas as pd
    PANDAS_AVAILABLE = True
except ImportError:
    PANDAS_AVAILABLE = False
    try:
        import openpyxl
        OPENPYXL_AVAILABLE = True
    except ImportError:
        OPENPYXL_AVAILABLE = False

# --- Cấu hình ---
# Nếu có tham số dòng lệnh, dùng file đó
if len(sys.argv) > 1:
    json_input = sys.argv[1]
else:
    json_input = "json_files/20251008_lights_status_with_mac.json"

# Tự động tạo tên file CSV từ tên file JSON
if json_input.endswith("_lights_status_with_mac.json"):
    csv_filename = os.path.basename(json_input).replace("_lights_status_with_mac.json", "_lights_status.csv")
else:
    csv_filename = os.path.basename(json_input).replace(".json", ".csv")

# Đường dẫn đầy đủ của file CSV output
csv_output = os.path.join("csv_files", csv_filename)

# --- Đọc file Excel để lấy mapping MAC -> Location ---
mac_location_map = {}
excel_file = "MAC_Location_light.xlsx"

if os.path.exists(excel_file):
    try:
        if PANDAS_AVAILABLE:
            # Đọc file Excel với pandas
            df = pd.read_excel(excel_file)
            
            # Tìm cột MAC Address và Location
            mac_col = None
            loc_col = None
            
            for col in df.columns:
                col_lower = str(col).lower()
                if 'mac' in col_lower and 'address' in col_lower:
                    mac_col = col
                elif 'location' in col_lower:
                    loc_col = col
            
            if mac_col and loc_col:
                for _, row in df.iterrows():
                    mac = str(row[mac_col]).strip().lower() if pd.notna(row[mac_col]) else ""
                    location = str(row[loc_col]).strip() if pd.notna(row[loc_col]) else ""
                    
                    # Chuẩn hóa MAC: loại bỏ dấu hai chấm, gạch ngang, khoảng trắng
                    mac = mac.replace(':', '').replace('-', '').replace(' ', '')
                    
                    if mac and mac != 'nan' and len(mac) >= 12:
                        mac_location_map[mac] = location
                        
        elif OPENPYXL_AVAILABLE:
            # Đọc file Excel với openpyxl
            from openpyxl import load_workbook
            wb = load_workbook(excel_file)
            ws = wb.active
            
            # Tìm header row và column index
            headers = []
            mac_col_idx = None
            loc_col_idx = None
            
            for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if row_idx == 1:  # Giả sử header ở dòng đầu
                    headers = [str(cell).strip() if cell else "" for cell in row]
                    
                    for idx, header in enumerate(headers):
                        header_lower = header.lower()
                        if 'mac' in header_lower and 'address' in header_lower:
                            mac_col_idx = idx
                        elif 'location' in header_lower:
                            loc_col_idx = idx
                else:
                    if mac_col_idx is not None and loc_col_idx is not None:
                        mac = str(row[mac_col_idx]).strip().lower() if row[mac_col_idx] else ""
                        location = str(row[loc_col_idx]).strip() if row[loc_col_idx] else ""
                        
                        # Chuẩn hóa MAC
                        mac = mac.replace(':', '').replace('-', '').replace(' ', '')
                        
                        if mac and mac != 'none' and len(mac) >= 12:
                            mac_location_map[mac] = location
        else:
            print("⚠️ Cần cài đặt pandas hoặc openpyxl để đọc file Excel")
            print("   Chạy: pip install pandas openpyxl")
            
    except Exception as e:
        print(f"⚠️ Lỗi khi đọc file Excel: {e}")
        print("   Tiếp tục mà không có thông tin Location...")

if mac_location_map:
    print(f"✅ Đã tải {len(mac_location_map)} mapping MAC -> Location từ file Excel")
else:
    print(f"⚠️ Không tìm thấy file hoặc không đọc được: {excel_file}")
    print("   Tiếp tục mà không có thông tin Location...")

# --- Đọc file JSON ---
with open(json_input, "r", encoding="utf-8") as f:
    data = json.load(f)

# --- Parse CRON schedule thành timestamp ---
def parse_cron_to_datetime(cron_str, base_date):
    """
    Parse CRON format: "00 30 17 ? * SUN,MON,TUE,WED,THU,FRI,SAT *"
    Format: second minute hour day-of-month month day-of-week year
    Returns: datetime object
    """
    parts = cron_str.split()
    if len(parts) >= 3:
        second = int(parts[0]) if parts[0].isdigit() else 0
        minute = int(parts[1]) if parts[1].isdigit() else 0
        hour = int(parts[2]) if parts[2].isdigit() else 0
        
        # Tạo datetime với ngày từ base_date
        dt = datetime(base_date.year, base_date.month, base_date.day, hour, minute, second)
        return dt
    return None

# Tìm ngày bắt đầu và kết thúc từ status_records
status_records = data.get("relay_status_history", [])
if status_records:
    first_timestamp = status_records[0]["timestamp"]
    last_timestamp = status_records[-1]["timestamp"]
    start_date = datetime.fromisoformat(first_timestamp.split('T')[0])
    end_date = datetime.fromisoformat(last_timestamp.split('T')[0])
    # Thêm 1 ngày để bao gồm cả ngày cuối
    end_date = end_date + timedelta(days=1)
else:
    # Fallback: dùng ngày từ tên file log
    log_file = data.get("summary", {}).get("log_file", "")
    date_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', log_file)
    if date_match:
        year, month, day = map(int, date_match.groups())
        start_date = datetime(year, month, day)
        end_date = start_date + timedelta(days=1)
    else:
        start_date = datetime.now()
        end_date = start_date + timedelta(days=1)

# --- Tạo records từ schedules ---
schedule_records = []
schedules = data.get("schedules", [])

for schedule in schedules:
    cron_str = schedule.get("schedule_cron", "")
    execute_actions = schedule.get("execute_actions", [])
    
    if not cron_str or not execute_actions:
        continue
    
    # Tạo timestamp cho mỗi ngày trong khoảng thời gian
    current_date = start_date
    while current_date <= end_date:
        schedule_dt = parse_cron_to_datetime(cron_str, current_date)
        
        if schedule_dt:
            timestamp = schedule_dt.isoformat()
            
            # Tạo record cho mỗi device trong execute_actions
            for action in execute_actions:
                device_mac = action.get("device_mac", "")
                status = action.get("action", "")  # "ON" or "OFF"
                
                if device_mac:
                    # Chuẩn hóa device_mac để match với Excel
                    normalized_mac = device_mac.replace(':', '').replace('-', '').replace(' ', '').lower()
                    location = mac_location_map.get(normalized_mac, "")
                    
                    schedule_records.append({
                        "timestamp": timestamp,
                        "device_mac": device_mac,
                        "status": status,
                        "location": location
                    })
        
        current_date += timedelta(days=1)

# --- Tạo records từ status_history ---
status_history_records = []

for record in status_records:
    timestamp = record.get("timestamp", "")
    lights = record.get("lights", [])
    
    for light in lights:
        device_mac = light.get("device_mac", "")
        status = light.get("status", "")  # "ON" or "OFF"
        
        if device_mac:
            # Chuẩn hóa device_mac để match với Excel
            normalized_mac = device_mac.replace(':', '').replace('-', '').replace(' ', '').lower()
            location = mac_location_map.get(normalized_mac, "")
            
            status_history_records.append({
                "timestamp": timestamp,
                "device_mac": device_mac,
                "status": status,
                "location": location
            })

# --- Gộp và sắp xếp tất cả records theo timestamp ---
all_records = schedule_records + status_history_records
all_records.sort(key=lambda x: (x["timestamp"], x["device_mac"]))

# --- Xuất ra CSV ---
if all_records:
    with open(csv_output, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["timestamp", "device_mac", "status", "location"])
        writer.writeheader()
        writer.writerows(all_records)
    
    # Đếm số records có location
    records_with_location = sum(1 for r in all_records if r.get("location"))
    
    print(f"\n✅ Đã xuất {len(all_records)} bản ghi ra file: {csv_output}")
    print(f"   - Từ schedules: {len(schedule_records)} bản ghi")
    print(f"   - Từ status_history: {len(status_history_records)} bản ghi")
    print(f"   - Có thông tin location: {records_with_location} bản ghi")
    print(f"\n📊 Cột CSV: timestamp, device_mac, status, location")
else:
    print("⚠️ Không có dữ liệu để xuất!")

