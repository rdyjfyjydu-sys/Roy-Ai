# ROY Core v3 — Research & Chat Engine

هذه نسخة Backend مستقلة مع واجهة اختبار صغيرة. تم تصميمها لتكون نواة يمكن ربطها لاحقاً بموقع ROY AI، وليست نموذجاً لغوياً مدرّباً جديداً.

## المتطلبات
- Python 3.10 أو أحدث
- اتصال إنترنت لميزة البحث
- Ollama اختياري لتوليد الإجابات بواسطة نموذج محلي

## التشغيل على Windows
```powershell
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
افتح: http://127.0.0.1:8000/web/index.html
توثيق API: http://127.0.0.1:8000/docs

## تشغيل Ollama (اختياري)
ثبت Ollama من موقعه الرسمي، ثم اسحب نموذجاً صغيراً مناسباً لذاكرة الجهاز:
```bash
ollama pull qwen2.5:1.5b
```
اترك Ollama يعمل في الخلفية. غيّر `OLLAMA_MODEL` في `.env` إذا استخدمت اسماً مختلفاً.
على جهاز RAM 8GB أغلق البرامج الثقيلة، وقد يكون توليد الإجابات بطيئاً حسب المعالج.

## API
- `GET /api/health`
- `POST /api/search` body: `{"query":"Python latest release","max_results":5}`
- `POST /api/chat` body: `{"message":"اشرح ...","use_search":true}`

## ملاحظات مهمة
- نتائج البحث قد تكون ناقصة أو غير متاحة مؤقتاً؛ راجع الروابط قبل الاعتماد عليها.
- عند غياب Ollama، يعيد API حالة `engine=unavailable` بوضوح ولا يدّعي أنه ولّد إجابة.
- لا تعرض الخادم مباشرة على الإنترنت بهذه الإعدادات. قبل النشر العام أضف مصادقة، تحديد معدل الطلبات، حدوداً للتكلفة، سجلات آمنة، HTTPS، وتقييد CORS إلى نطاق موقعك.
- هذه النسخة لا تحتوي على حسابات مستخدمين أو قاعدة بيانات بعد. سنضيفها في مرحلة الموقع.
