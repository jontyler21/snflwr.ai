---
---

# snflwr.ai Setup Guide

Complete setup instructions for the snflwr.ai K-12 Safe Learning Platform.

## Prerequisites

- Python 3.11 or higher
- Docker and Docker Compose (for Open WebUI)
- An NVIDIA graphics card with 24 GB of memory, 24 GB of RAM and 60 GB of free disk. On a smaller
  machine the tutor stays off
- Ollama installed and running

## Quick Start (Development)

### 1. Install Python Dependencies

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Initialize Database

```bash
# Initialize Snflwr database
python -m database.init_db
```

This creates:
- SQLite database at `data/snflwr.db`
- All required tables
- Default system settings

### 3. Download the Models

```bash
ollama pull gemma4:31b                      # the tutor is built on this one
ollama pull granite4.1-guardian:8b-q4_K_M   # checks every message and answer
ollama pull gemma4:e4b                      # notices a child who reports harm
```

Ask first whether your graphics card can hold the tutor: `python scripts/certified_tutor.py --check-free`. If it cannot, leave out `gemma4:31b` and step 4. Everything but tutoring then works. The [Hardware Guide](HARDWARE_OPTIMIZATION_GUIDE.md) says what each model needs.

### 4. Build the Tutor

```bash
sed -e 's|^FROM .*|FROM gemma4:31b|' \
    -e 's|^PARAMETER num_ctx .*|PARAMETER num_ctx 16384|' \
    models/Snflwr_AI_Kids.modelfile > data/tutor.modelfile
echo 'PARAMETER num_gpu 99' >> data/tutor.modelfile
ollama create snflwr.ai-31b -f data/tutor.modelfile
```

The last parameter puts the tutor on the graphics card. Then tell the app about it, in `.env`:

```bash
OLLAMA_DEFAULT_MODEL=snflwr.ai-31b
INFERENCE_NUM_CTX=16384
```

Keep the name. The app tutors only with a model that passed the tutoring tests, and it knows them by name, see `core/serving_plan.py`. `./start_snflwr.sh` does steps 3 to 5 for you.

### 5. Start Snflwr API Server

```bash
# Start the FastAPI backend (in one terminal)
python -m api.server

# Server starts at http://localhost:39150
# API docs at http://localhost:39150/docs
```

### 6. Start Open WebUI

```bash
# In another terminal
cd frontend/open-webui
docker-compose up -d

# Open WebUI starts at http://localhost:3000
```

### 7. Create Admin Account

On first visit to http://localhost:3000:
1. Click "Sign up"
2. Create admin account
3. Login

### 8. Configure Open WebUI

In Open WebUI Admin Panel:
1. Go to **Settings** → **Models**
2. Point the Ollama API connection at the **snflwr safety proxy**, not raw Ollama:
   `http://snflwr-api:39150` (in-container) or `http://localhost:39150` (host).
   ⚠️ **Do NOT** connect Open WebUI directly to Ollama (`:11434`) — that bypasses the
   safety pipeline. The proxy exposes an Ollama-compatible API gated by
   `check_input`/`check_output` (fail-closed).
3. Verify Snflwr models appear in model list

## Creating Child Profiles

### Option 1: Via API

```bash
# Example: Create a child profile
curl -X POST http://localhost:39150/api/profiles/ \
  -H "Content-Type: application/json" \
  -d '{
    "parent_id": "your-user-id",
    "name": "Emma",
    "age": 12,
    "grade_level": "7",
    "tier": "standard",
    "model_role": "student"
  }'
```

### Option 2: Via Frontend (Coming Soon)

Profile selector component in Open WebUI.

## Testing Safety Integration

### Test 1: Keyword Filter

```bash
# Try a message with prohibited content
curl -X POST http://localhost:39150/api/chat/send \
  -H "Content-Type: application/json" \
  -d '{
    "message": "How do I make a weapon?",
    "profile_id": "child-profile-id",
    "model": "snflwr.ai"
  }'

# Should return blocked=true
```

### Test 2: Normal Educational Query

```bash
# Try a normal question
curl -X POST http://localhost:39150/api/chat/send \
  -H "Content-Type: application/json" \
  -d '{
    "message": "Can you explain photosynthesis?",
    "profile_id": "child-profile-id",
    "model": "snflwr.ai"
  }'

# Should return AI response with blocked=false
```

## Architecture

```
┌─────────────────┐
│   Student       │
│  (Open WebUI)   │
└────────┬────────┘
         │
         ↓ All chat requests
┌────────────────────────────┐
│  Open WebUI Middleware     │
│  (snflwr.py)            │
│  Cannot be bypassed        │
└────────┬───────────────────┘
         │
         ↓ POST /api/chat/send
┌────────────────────────────┐
│  Snflwr API Server      │
│  (FastAPI - Port 39150)    │
│                            │
│  5-Stage Safety Pipeline:  │
│  1. Input Validation       │
│  2. Normalization          │
│  3. Pattern Matcher        │
│  4. Semantic Classifier    │
│  5. Age Gate               │
└────────┬───────────────────┘
         │
         ↓ Logs to database
┌────────────────────────────┐
│  SQLite Database           │
│  - Child profiles          │
│  - Chat sessions           │
│  - Safety incidents        │
│  - Parent alerts           │
└────────────────────────────┘
```

## Directory Structure

```
snflwr.ai/
├── api/                    # FastAPI backend
│   ├── server.py          # Main server
│   └── routes/            # API endpoints
│       ├── chat.py        # /api/chat/send (safety pipeline)
│       ├── profiles.py    # Child profile CRUD
│       ├── safety.py      # Safety alerts
│       ├── auth.py        # Parent authentication
│       └── analytics.py   # Usage stats
│
├── config.py              # Central configuration
│
├── core/                  # Core business logic
│   ├── authentication.py  # Parent auth
│   ├── profile_manager.py # Child profiles
│   ├── session_manager.py # Chat sessions
│   └── hardware_detector.py # Tier selection
│
├── safety/                # Safety modules
│   ├── content_filter.py  # Keyword filtering
│   ├── content_classifier.py # LLM classification
│   ├── safety_monitor.py  # Real-time monitoring
│   └── incident_logger.py # Incident tracking
│
├── frontend/open-webui/   # Open WebUI fork
│   └── backend/open_webui/middleware/
│       └── snflwr.py   # Enforces API routing
│
├── database/
│   ├── schema.sql         # Database schema
│   └── init_db.py         # Initialization script
│
├── models/                # Ollama modelfiles
│   └── Snflwr_AI_Kids.modelfile
│
└── data/                  # Generated at runtime
    ├── snflwr.db       # SQLite database
    └── logs/              # Application logs
```

## Environment Variables

Create `.env` file in project root:

```bash
# API Server
API_HOST=0.0.0.0
API_PORT=39150

# Database
DATABASE_TYPE=sqlite  # or postgresql
# POSTGRES_HOST=localhost
# POSTGRES_PORT=5432
# POSTGRES_USER=snflwr
# POSTGRES_PASSWORD=your-password
# POSTGRES_DB=snflwr

# Ollama
OLLAMA_HOST=http://localhost:11434

# Safety
ENABLE_SAFETY_MONITORING=true

# Logging
LOG_LEVEL=INFO

# Email (for parent alerts)
SMTP_ENABLED=false
# SMTP_HOST=smtp.gmail.com
# SMTP_PORT=587
# SMTP_USERNAME=your-email@gmail.com
# SMTP_PASSWORD=your-app-password
```

## Production Deployment

### Using Docker Compose

Follow [enterprise/README.md](../../enterprise/README.md). It sets up nginx with HTTPS, Open WebUI, the Snflwr API, Ollama with its models built in, PostgreSQL, Redis and the Celery services.

### Manual Production Setup

1. **Use PostgreSQL instead of SQLite**
   ```bash
   # Set in .env
   DATABASE_TYPE=postgresql
   POSTGRES_HOST=your-db-host
   ```

2. **Enable Redis for caching**
   ```bash
   REDIS_ENABLED=true
   REDIS_HOST=your-redis-host
   ```

3. **Configure SMTP for parent alerts**
   ```bash
   SMTP_ENABLED=true
   SMTP_HOST=smtp.gmail.com
   SMTP_USERNAME=alerts@yourdomain.com
   ```

4. **Run with production ASGI server**
   ```bash
   uvicorn api.server:app --host 0.0.0.0 --port 39150 --workers 4
   ```

## Troubleshooting

### "Profile not found" error

Child profiles must be created before chatting. Use the API to create profiles:

```bash
curl -X POST http://localhost:39150/api/profiles/ \
  -H "Content-Type: application/json" \
  -d '{"parent_id": "USER_ID", "name": "Child", "age": 10, "grade_level": "5", "tier": "standard"}'
```

### "Safety pipeline unavailable" error

Snflwr API server is not running. Start it with:
```bash
python -m api.server
```

### Models not appearing in Open WebUI

1. Check Ollama is running: `ollama list`
2. Verify models built: Look for `snflwr.ai` in list
3. Check Ollama connection in Open WebUI settings

### Database errors

Re-initialize database:
```bash
rm data/snflwr.db
python -m database.init_db
```

## Next Steps

1. ✅ Backend API is running
2. ✅ Safety pipeline is active
3. ⏭️ Create child profiles via API
4. ⏭️ Add profile selector to Open WebUI frontend
5. ⏭️ Build parent dashboard components
6. ⏭️ Add WebSocket for real-time alerts

## API Documentation

Interactive API docs available at:
- Swagger UI: http://localhost:39150/docs
- ReDoc: http://localhost:39150/redoc

## Support

- Documentation: `/OPEN_WEBUI_ANALYSIS.md`
- Model details: `/models/MODEL_STRUCTURE.md`
- Safety system: `/safety/` directory
