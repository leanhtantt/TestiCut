# TestiCut 🎬

**TestiCut** là ứng dụng web giúp bạn cắt, chỉnh sửa và tạo nội dung từ video một cách tự động. Project sử dụng AI (Whisper + Gemini) để phân tích, xử lý và tạo ra các đoạn video chất lượng cao.

## Tính năng chính

- 📹 **Nhận diện & chỉ định thời gian** - Sử dụng Whisper để nhận diện nội dung video
- 🎯 **Phân loại Q&A** - Tự động xác định câu hỏi và câu trả lời
- ✂️ **Cắt video tự động** - Cắt các đoạn video dựa trên nội dung
- 🔊 **Xử lý âm thanh** - Loại bỏ từ lấp liếc và tối ưu chất lượng
- 📝 **Tạo nội dung** - Sinh tự động SRT, caption, description
- 💾 **Xuất file** - Hỗ trợ xuất video, SRT, JSON

## Yêu cầu hệ thống

### Bắt buộc
- **Python** 3.8+
- **FFmpeg** (để xử lý video)
- **Node.js** 14+ (tùy chọn, nếu dùng whisper_tool riêng)
- **RAM**: Tối thiểu 4GB (khuyến nghị 8GB+)
- **Disk**: Tối thiểu 5GB cho workspace

### API Keys & Services
- **Gemini API Key** (từ Google AI Studio)
- **Whisper API Service** (Docker hoặc API endpoint)

## Hướng dẫn cài đặt

### 1️⃣ Clone và vào thư mục project

```bash
cd /path/to/TestiCut
```

### 2️⃣ Cài đặt Python Dependencies

```bash
pip install -r requirements.txt
```

**Các package chính:**
- `flask>=3.0.0` - Web framework
- `requests>=2.31.0` - HTTP client
- `python-dotenv>=1.0.0` - Environment variables
- `google-genai>=1.0.0` - Gemini API
- `ffmpeg-python>=0.2.0` - Video processing

### 3️⃣ Cài đặt FFmpeg

#### Windows (PowerShell)
```powershell
# Cách 1: Sử dụng Chocolatey
choco install ffmpeg

# Cách 2: Sử dụng Scoop
scoop install ffmpeg
```

#### macOS
```bash
brew install ffmpeg
```

#### Linux (Ubuntu/Debian)
```bash
sudo apt-get update
sudo apt-get install ffmpeg
```

**Kiểm tra cài đặt:**
```bash
ffmpeg -version
```

### 4️⃣ Cấu hình Environment Variables

Sao chép file `.env.example` thành `.env`:

```bash
cp .env.example .env
```

Chỉnh sửa file `.env` và điền thông tin:

```env
# Whisper Docker API
WHISPER_BASE_URL=http://localhost:9000
WHISPER_MODEL=Systran/faster-whisper-large-v3

# Gemini API (bắt buộc)
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.0-flash

# App settings
WORKSPACE_DIR=./workspace
OUTPUT_DIR=./workspace
FLASK_PORT=5000
FLASK_DEBUG=true

# Filler words (từ lấp liếc tiếng Việt)
FILLER_WORDS=ừm,ờ,à,ừ,thì là,cái là,kiểu như,thì,ờ thì,à thì
FILLER_THRESHOLD=3
```

### 5️⃣ Cài đặt Whisper Service (Tùy chọn)

Nếu chạy Whisper dưới dạng Docker:

```bash
docker run -d \
  -p 9000:8000 \
  openai/whisper-api:latest
```

Hoặc sử dụng API endpoint có sẵn bằng cách sửa `WHISPER_BASE_URL`.

### 6️⃣ Lấy Gemini API Key

1. Truy cập [Google AI Studio](https://aistudio.google.com/app/apikey)
2. Click "Create API key"
3. Copy key và paste vào `.env`:
   ```env
   GEMINI_API_KEY=your_key_here
   ```

## Chạy ứng dụng

### Chế độ Development

```bash
python app.py
```

Ứng dụng sẽ chạy tại: **http://localhost:5000**

### Chế độ Production

```bash
# Sử dụng Gunicorn (cài thêm: pip install gunicorn)
gunicorn -w 4 -b 0.0.0.0:5000 app.py
```

## Cấu trúc Project

```
TestiCut/
├── app.py                    # Flask main server
├── analyze.py               # Video analysis module
├── transcribe.py            # Whisper transcription
├── match_qa.py              # Q&A matching logic
├── generate_content.py       # Content generation (SRT, etc)
├── export.py                # Export videos & files
├── correct_srt.py           # SRT file corrections
├── project_setup.py         # Project initialization
│
├── frontend/                # Web UI (Frontend)
│   ├── index.html
│   ├── app.js
│   └── style.css
│
├── utils/                   # Utility modules
│   ├── ffmpeg_helper.py     # FFmpeg operations
│   ├── srt_parser.py        # SRT file parsing
│   └── timecode.py          # Timecode utilities
│
├── whisper_tool/            # Whisper standalone service (tùy chọn)
│   ├── app.py
│   ├── requirements.txt
│   └── templates/
│
├── api/                     # API documentation
│   └── whisper_openapi.json
│
├── workspace/               # Output & temp files
├── requirements.txt         # Python dependencies
├── .env.example            # Environment template
└── .gitignore              # Git ignore rules
```

## Các lệnh hữu ích

### Development & Testing

```bash
# Xem git history
git log --oneline

# Kiểm tra thay đổi
git status

# Run specific module
python transcribe.py --help
python analyze.py --help
```

### Cleanup

```bash
# Xóa Python cache
python -m compileall -b
find . -type d -name __pycache__ -exec rm -r {} +

# Xóa workspace cũ
rm -rf workspace/*
```

## Troubleshooting

### ❌ "FFmpeg not found"
- **Giải pháp:** Cài đặt FFmpeg (xem bước 3 ở trên) và thêm vào PATH

### ❌ "GEMINI_API_KEY is required"
- **Giải pháp:** Chắc chắn bạn đã điền API key vào `.env` file

### ❌ "Connection refused" khi gọi Whisper API
- **Giải pháp:** Kiểm tra Whisper service đang chạy và `WHISPER_BASE_URL` đúng

### ❌ "Port 5000 already in use"
- **Giải pháp:** Thay đổi `FLASK_PORT` trong `.env` hoặc dừng ứng dụng khác

### ❌ Lỗi CORS
- **Giải pháp:** Kiểm tra CORS headers trong `app.py`

## Tài liệu thêm

- [Whisper Documentation](https://github.com/openai/whisper)
- [Google Gemini API](https://ai.google.dev/)
- [Flask Documentation](https://flask.palletsprojects.com/)
- [FFmpeg Documentation](https://ffmpeg.org/documentation.html)

## Đóng góp

Nếu bạn muốn đóng góp, vui lòng:
1. Fork project
2. Tạo branch feature (`git checkout -b feature/AmazingFeature`)
3. Commit changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

## License

MIT License - xem file `LICENSE` để biết chi tiết.

---

**Có câu hỏi?** Tạo issue hoặc liên hệ support.

**Phiên bản:** 1.0.0  
**Cập nhật lần cuối:** 2026-05-08
