@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt || exit /b 1
echo Tagrail API: http://localhost:8000  (docs: /api/docs)
python -m uvicorn app.main:app --reload --port 8000
