from flask import Flask, render_template, request, Response, jsonify
import requests
import os
import traceback
import sys

app = Flask(__name__)

# URL của Docker Whisper đang chạy
WHISPER_API_URL = "http://localhost:8000/v1/audio/transcriptions"

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/transcribe", methods=["POST"])
def transcribe():
    print("\n--- Nhận yêu cầu bóc băng mới ---")
    if 'file' not in request.files:
        print("Lỗi: Không tìm thấy file trong request")
        return jsonify({"error": "Không tìm thấy file"}), 400
        
    file = request.files['file']
    if file.filename == '':
        print("Lỗi: Tên file rỗng")
        return jsonify({"error": "File rỗng"}), 400

    language = request.form.get("language", "")
    
    print(f"File tải lên: {file.filename}")
    print(f"Ngôn ngữ chọn: {language}")
    
    try:
        # Đọc trực tiếp file vào RAM (ngăn lỗi stream của requests)
        file_bytes = file.read()
        print(f"Đã đọc file vào bộ nhớ ({len(file_bytes)} bytes).")
        
        files_payload = {
            'file': (file.filename, file_bytes, file.mimetype)
        }
        data_payload = {
            'response_format': 'srt'
        }
        
        if language:
            data_payload['language'] = language
            
        print(f"Đang gửi request tới {WHISPER_API_URL} ... Xin hãy đợi...")
        response = requests.post(WHISPER_API_URL, files=files_payload, data=data_payload)
        print(f"Whisper trả về mã HTTP: {response.status_code}")
        
        if response.status_code == 200:
            print("Nhận file .srt thành công! Đang trả về client.")
            return Response(
                response.text,
                mimetype="text/plain",
                headers={"Content-disposition": f"attachment; filename=transcript.srt"}
            )
        else:
            print(f"Lỗi Whisper API: {response.text}")
            return jsonify({"error": f"Lỗi từ Whisper: {response.text[:200]}"}), response.status_code
            
    except requests.exceptions.ConnectionError:
        print("Lỗi ConnectionError: Không thể kết nối tới Docker ở port 8000.")
        return jsonify({"error": "Không thể kết nối tới Docker Whisper ở localhost:8000"}), 500
    except Exception as e:
        print("Lỗi bất ngờ xảy ra khi bóc băng!")
        traceback.print_exc()
        return jsonify({"error": f"Lỗi máy chủ nội bộ: {str(e)}"}), 500

if __name__ == "__main__":
    import webbrowser
    from threading import Timer
    
    # Mở sẵn trình duyệt sau 1 giây
    Timer(1.0, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    
    print("==================================================")
    print("Sever dang chay tai: http://127.0.0.1:5000")
    print("WARNING: Cua so nay dung de log thong tin")
    print("==================================================")
    
    # Chạy single-threaded giúp dễ trace log lỗi hơn, không ảnh hưởng web cục bộ
    app.run(host="0.0.0.0", port=5000)
