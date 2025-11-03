import re
import json
from datetime import datetime
from collections import OrderedDict

# --- Cấu hình ---
log_path = "log_files/smc-20251008.log"
output_path = "json_files/20251008_lights_status_with_mac.json"

# --- Đọc file log ---
try:
    # Thử các encoding phổ biến
    encodings_to_try = ['utf-8', 'latin-1', 'cp1252', 'utf-16']
    log_content = None
    
    for encoding in encodings_to_try:
        try:
            with open(log_path, "r", encoding=encoding, errors="ignore") as f:
                log_content = f.read()
            break
        except:
            continue
    
    if log_content is None:
        raise Exception("Không thể đọc file với bất kỳ encoding nào")
        
except FileNotFoundError:
    print(f"LỖI: Không tìm thấy file log tại: {log_path}")
    exit()
except Exception as e:
    print(f"LỖI: Không thể đọc file. Lỗi: {e}")
    exit()

if len(log_content) == 0:
    print("LỖI: File log bị rỗng hoặc đọc file thất bại!")
    exit()

# --- 1. Xây dựng bản đồ Gateway -> danh sách Device MACs ---
gateway_devices = OrderedDict()
current_gateway = None

# Tìm tất cả các dòng trong log
lines = log_content.split('\n')

for line in lines:
    # Tìm Gateway MAC
    gateway_match = re.search(r"Gateway mac:\s*([a-fA-F0-9]+)", line, re.IGNORECASE)
    if gateway_match:
        current_gateway = gateway_match.group(1).lower()
        if current_gateway not in gateway_devices:
            gateway_devices[current_gateway] = []
    
    # Tìm Device MAC được add vào gateway hiện tại
    device_match = re.search(r"Add new device mac:\s*([a-fA-F0-9]+)", line, re.IGNORECASE)
    if device_match and current_gateway:
        device_mac = device_match.group(1).lower()
        # Bỏ qua MAC không hợp lệ
        if device_mac.startswith('xbb') or len(device_mac) < 10:
            continue
        if device_mac not in gateway_devices[current_gateway]:
            gateway_devices[current_gateway].append(device_mac)

if len(gateway_devices) == 0:
    print("LỖI: Không tìm thấy gateway nào trong log. Vui lòng kiểm tra lại file log.")
    exit()

# --- 2. Parse lịch trình (AddRule/SetGWScene) ---

# Pattern để tìm AddRule blocks với SetGWScene
addrule_pattern = re.compile(
    r'AddRule\s+(\{[^}]*"ID"[^}]*"TYPCMD"\s*:\s*"SetGWScene".*?\n\})',
    re.IGNORECASE | re.DOTALL
)

schedules = []

for match in addrule_pattern.finditer(log_content):
    json_blob = match.group(1)
    
    # Extract ID
    id_match = re.search(r'"ID"\s*:\s*(\d+)', json_blob)
    # Extract RQI
    rqi_match = re.search(r'"RQI"\s*:\s*"([^"]+)"', json_blob)
    # Extract schedule
    schedule_match = re.search(r'"schedule"\s*:\s*"([^"]+)"', json_blob)
    
    if not (id_match and rqi_match):
        continue
    
    rule_id = int(id_match.group(1))
    rqi = rqi_match.group(1)
    schedule_cron = schedule_match.group(1) if schedule_match else "N/A"
    
    # Extract execute relay states and map to devices
    # Find gateway (usually in nearby context)
    gateway_mac = list(gateway_devices.keys())[0] if gateway_devices else "unknown"
    devices = gateway_devices.get(gateway_mac, [])
    
    execute_actions = []
    for relay_num in range(1, 5):
        relay_pattern = re.compile(rf'"Relay_{relay_num}"\s*:\s*(true|false)', re.IGNORECASE)
        relay_match = relay_pattern.search(json_blob)
        if relay_match:
            relay_status = relay_match.group(1).lower() == "true"
            relay_idx = relay_num - 1
            
            # Map to device MAC
            if relay_idx < len(devices):
                device_mac = devices[relay_idx]
            else:
                device_mac = f"{gateway_mac}_relay_{relay_num}"
            
            execute_actions.append({
                "device_mac": device_mac,
                "relay_number": relay_num,
                "action": "ON" if relay_status else "OFF",
                "action_bool": relay_status
            })
    
    schedules.append({
        "rule_id": rule_id,
        "rqi": rqi,
        "gateway_mac": gateway_mac,
        "schedule_type": "SetGWScene",
        "schedule_cron": schedule_cron,
        "execute_actions": execute_actions
    })

# --- 3. Parse các dòng "Gw relay status" ---

# Pattern để tìm các dòng relay status
# [timestamp] ... Gw relay status: {json}
relay_status_pattern = re.compile(
    r'\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\].*?Gw relay status:\s*(\{[^}]*"Device"[^}]*"Relay_[1-4]"[^}]*\})',
    re.IGNORECASE | re.DOTALL
)

# Pattern để trích xuất thông tin từ JSON blob
device_pattern = re.compile(r'"Device"\s*:\s*"([^"]+)"', re.IGNORECASE)
relay_patterns = {
    1: re.compile(r'"Relay_1"\s*:\s*(true|false)', re.IGNORECASE),
    2: re.compile(r'"Relay_2"\s*:\s*(true|false)', re.IGNORECASE),
    3: re.compile(r'"Relay_3"\s*:\s*(true|false)', re.IGNORECASE),
    4: re.compile(r'"Relay_4"\s*:\s*(true|false)', re.IGNORECASE),
}

# Thu thập dữ liệu
data = []

for match in relay_status_pattern.finditer(log_content):
    timestamp_str = match.group(1)
    json_blob = match.group(2)
    
    # Parse timestamp
    try:
        timestamp_dt = datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M:%S")
        iso_timestamp = timestamp_dt.isoformat()
    except Exception:
        iso_timestamp = timestamp_str
    
    # Trích xuất Device (Gateway MAC)
    device_match = device_pattern.search(json_blob)
    if not device_match:
        continue
    
    gateway_mac = device_match.group(1).lower()
    
    # Lấy danh sách devices của gateway này
    devices = gateway_devices.get(gateway_mac, [])
    
    # Parse relay status
    relay_statuses = {}
    for relay_num, pattern in relay_patterns.items():
        relay_match = pattern.search(json_blob)
        if relay_match:
            relay_statuses[relay_num] = (relay_match.group(1).lower() == "true")
    
    # Kiểm tra có đủ thông tin không
    if len(relay_statuses) == 0:
        continue
    
    # Ánh xạ relay -> device MAC
    lights = []
    for relay_num in sorted(relay_statuses.keys()):
        relay_idx = relay_num - 1  # Relay_1 -> index 0
        
        # Lấy device MAC tương ứng
        if relay_idx < len(devices):
            device_mac = devices[relay_idx]
        else:
            # Fallback nếu không có đủ device MAC
            device_mac = f"{gateway_mac}_relay_{relay_num}"
        
        lights.append({
            "device_mac": device_mac,
            "relay_number": relay_num,
            "status": "ON" if relay_statuses[relay_num] else "OFF",
            "status_bool": relay_statuses[relay_num]
        })
    
    # Thêm vào kết quả
    data.append({
        "timestamp": iso_timestamp,
        "gateway_mac": gateway_mac,
        "lights": lights
    })

# --- 4. Xuất kết quả ra file JSON ---
output_data = {
    "summary": {
        "log_file": log_path,
        "gateways": len(gateway_devices),
        "total_devices": sum(len(devices) for devices in gateway_devices.values()),
        "schedules_found": len(schedules),
        "status_records": len(data)
    },
    "gateway_devices": {
        gw: devices for gw, devices in gateway_devices.items()
    },
    "schedules": schedules,
    "relay_status_history": data
}

if len(data) == 0 and len(schedules) == 0:
    print("LỖI: Không tìm thấy dữ liệu nào để xuất!")
    exit()

with open(output_path, "w", encoding="utf-8") as f:
    json.dump(output_data, f, indent=2, ensure_ascii=False)