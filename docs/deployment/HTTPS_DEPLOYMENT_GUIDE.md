---
---

# HTTPS/TLS Deployment Guide
**snflwr.ai - Secure Production Deployment**

This guide covers setting up HTTPS/TLS for secure production deployment using nginx reverse proxy.

---

## Table of Contents
1. [Overview](#overview)
2. [Development Setup (Self-Signed)](#development-setup)
3. [Production Setup (Let's Encrypt)](#production-setup)
4. [Docker Compose Integration](#docker-compose-integration)
5. [Testing](#testing)
6. [Troubleshooting](#troubleshooting)
7. [Security Best Practices](#security-best-practices)

---

## Overview

### Architecture
```
Internet → Nginx (443/HTTPS) → FastAPI (8000/HTTP)
           Nginx (80/HTTP)  → Redirect to HTTPS
```

### What's Included
- ✅ Nginx reverse proxy configuration
- ✅ SSL/TLS termination
- ✅ HTTP to HTTPS redirection
- ✅ WebSocket support (wss://)
- ✅ Rate limiting
- ✅ Security headers
- ✅ HSTS (HTTP Strict Transport Security)
- ✅ Let's Encrypt auto-renewal

---

## Development Setup (Self-Signed Certificates)

Run these from the root of the repository. The rest of the setup is in [enterprise/README.md](../../enterprise/README.md).

```bash
# Generate a self-signed certificate in enterprise/nginx/ssl/
enterprise/nginx/ssl/generate-self-signed.sh

# Start the stack; nginx is part of it
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d --wait
```

### Access Your Site
- HTTP: http://localhost
- HTTPS: https://localhost (will show browser warning)

**Note:** Your browser will show a security warning for self-signed certificates. This is expected and safe for development.

---

## Production Setup (Let's Encrypt)

### Prerequisites
- Domain name pointed to your server's IP address
- Ports 80 and 443 open in firewall
- Root/sudo access

### Option 1: Automated Script (Recommended)

```bash
# Run Let's Encrypt setup script
sudo enterprise/setup-letsencrypt.sh

# Follow the prompts:
# - Enter your domain (e.g., snflwr.ai)
# - Enter your email for certificate notifications
```

### Option 2: Manual Setup

#### Step 1: Install Certbot
```bash
# Ubuntu/Debian
sudo apt-get update
sudo apt-get install certbot

# CentOS/RHEL
sudo yum install certbot
```

#### Step 2: Obtain Certificate
```bash
# Stop nginx if running
docker compose --env-file .env.production -f docker/compose/docker-compose.yml stop nginx

# Get certificate (standalone mode)
sudo certbot certonly --standalone \
  --preferred-challenges http \
  --email your-email@example.com \
  --agree-tos \
  --domain snflwr.ai \
  --domain www.snflwr.ai

# Certificates will be in: /etc/letsencrypt/live/snflwr.ai/
```

#### Step 3: Copy Certificates
```bash
# Copy to nginx ssl directory
sudo cp /etc/letsencrypt/live/snflwr.ai/fullchain.pem enterprise/nginx/ssl/
sudo cp /etc/letsencrypt/live/snflwr.ai/privkey.pem enterprise/nginx/ssl/
sudo cp /etc/letsencrypt/live/snflwr.ai/chain.pem enterprise/nginx/ssl/

# Set permissions
sudo chmod 644 enterprise/nginx/ssl/fullchain.pem
sudo chmod 600 enterprise/nginx/ssl/privkey.pem
sudo chmod 644 enterprise/nginx/ssl/chain.pem
```

#### Step 4: Update Nginx Config
```bash
# Replace the example domain with yours
sed -i 's/snflwr.example.com/your-domain.com/g' enterprise/nginx/nginx.conf
```

#### Step 5: Start Services
```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d --wait
```

### Auto-Renewal

Certificates expire every 90 days. The automated script (Option 1) installs `/etc/cron.daily/certbot-renew`, which stops nginx for the renewal, copies the renewed files into `enterprise/nginx/ssl/`, and starts nginx again. After a manual setup, do the same three things in your own job: nginx reads the copies, so `certbot renew` alone leaves the old certificate in use.

---

## Docker Compose Integration

### Start All Services
```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d --wait
```

### Start Only Nginx
```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d nginx
```

### View Logs
```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs -f nginx
```

### Restart Nginx (after config changes)
```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml restart nginx

# Or reload without downtime
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec nginx nginx -s reload
```

---

## Testing

### 1. Test HTTP to HTTPS Redirect
```bash
curl -I http://your-domain.com
# Should return: HTTP/1.1 301 Moved Permanently
# Location: https://your-domain.com
```

### 2. Test HTTPS
```bash
curl -I https://your-domain.com
# Should return: HTTP/2 200
```

### 3. Test WebSocket
```bash
# Should upgrade to WSS
wscat -c wss://your-domain.com/api/ws/monitor?token=YOUR_TOKEN
```

### 4. Test SSL Configuration
```bash
# Check SSL certificate
openssl s_client -connect your-domain.com:443 -servername your-domain.com

# Test SSL strength (requires sslscan)
sslscan your-domain.com
```

### 5. Online SSL Tests
- **SSL Labs**: https://www.ssllabs.com/ssltest/
  - Target Grade: **A+**
- **Security Headers**: https://securityheaders.com/
  - Target Grade: **A**

---

## Troubleshooting

### Certificate Errors

**Problem:** "Certificate not found" error
```bash
# Check certificate files exist
ls -la enterprise/nginx/ssl/

# Verify permissions
# fullchain.pem: 644
# privkey.pem: 600
```

**Solution:**
```bash
# Re-run certificate generation script
enterprise/nginx/ssl/generate-self-signed.sh  # Development
sudo enterprise/setup-letsencrypt.sh  # Production
```

### Connection Refused

**Problem:** Cannot connect to HTTPS

```bash
# Check if nginx is running
docker compose --env-file .env.production -f docker/compose/docker-compose.yml ps nginx

# Check nginx logs
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs nginx

# Test nginx config
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec nginx nginx -t
```

**Solution:**
```bash
# Restart nginx
docker compose --env-file .env.production -f docker/compose/docker-compose.yml restart nginx

# Check firewall
sudo ufw status
sudo ufw allow 443/tcp
```

### Rate Limiting Issues

**Problem:** Getting 429 Too Many Requests

**Solution:**
The limits count per visitor address, and everybody behind a school's address shares
them. "A whole school behind one address" in `enterprise/README.md` lists them. Raise the
one that nginx names in its log, in `enterprise/nginx/nginx.conf`, then restart nginx.

```bash
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec nginx \
  grep limiting /var/log/nginx/snflwr_error.log | tail
```

### WebSocket Connection Fails

**Problem:** WebSocket upgrade fails

**Solution:**
```bash
# Verify WebSocket configuration in enterprise/nginx/nginx.conf
# Should have:
proxy_http_version 1.1;
proxy_set_header Upgrade $http_upgrade;
proxy_set_header Connection "upgrade";
```

---

## Security Best Practices

### 1. Certificate Management
- ✅ Use Let's Encrypt for production (free, auto-renewal)
- ✅ Never commit private keys to git
- ✅ Set proper file permissions (600 for private keys)
- ✅ Monitor certificate expiration
- ✅ Use OCSP stapling (enabled by default)

### 2. SSL Configuration
- ✅ TLS 1.2 and 1.3 only (configured)
- ✅ Strong cipher suites (Mozilla Modern config)
- ✅ HSTS enabled (max-age 2 years)
- ✅ Disable SSL session tickets
- ✅ Enable OCSP stapling

### 3. Security Headers
All configured in nginx:
- ✅ `Strict-Transport-Security: max-age=63072000`
- ✅ `X-Frame-Options: DENY`
- ✅ `X-Content-Type-Options: nosniff`
- ✅ `X-XSS-Protection: 1; mode=block`
- ✅ `Referrer-Policy: strict-origin-when-cross-origin`

### 4. Rate Limiting
- ✅ Sign-in: 5 attempts/minute per account, and 100 failed attempts per 15 minutes per address
- ✅ Registration and password reset: 5 req/minute per address
- ✅ API endpoints: 10 req/second per address, with bursts of 200
- ✅ Configurable burst limits

### 5. Firewall Configuration
```bash
# Allow only necessary ports
sudo ufw allow 22/tcp   # SSH
sudo ufw allow 80/tcp   # HTTP (for redirects)
sudo ufw allow 443/tcp  # HTTPS
sudo ufw enable
```

### 6. Monitoring
```bash
# Check SSL certificate expiration
openssl x509 -in enterprise/nginx/ssl/fullchain.pem -noout -dates

# Monitor nginx logs
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs -f nginx | grep -E "429|401|403|500"
```

---

## File Structure

```
snflwr.ai/
├── .env.production                      # Written by scripts/setup_production.py
├── enterprise/
│   ├── setup-letsencrypt.sh             # Production certificate setup
│   └── nginx/
│       ├── nginx.conf                   # nginx config: put your domain here
│       └── ssl/
│           ├── generate-self-signed.sh  # Test certificate script
│           ├── fullchain.pem            # Certificate
│           ├── privkey.pem              # Private key
│           └── chain.pem                # Certificate chain
└── docker/compose/docker-compose.yml    # The whole stack, including nginx
```

---

## Quick Reference

### Commands Cheat Sheet

```bash
# Development
enterprise/nginx/ssl/generate-self-signed.sh
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d

# Production
sudo enterprise/setup-letsencrypt.sh
docker compose --env-file .env.production -f docker/compose/docker-compose.yml up -d

# Maintenance
docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs -f nginx          # View logs
docker compose --env-file .env.production -f docker/compose/docker-compose.yml restart nginx          # Restart nginx
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec nginx nginx -t    # Test config
docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec nginx nginx -s reload  # Reload config

# Certificate Renewal (manual)
sudo /etc/cron.daily/certbot-renew
```

### Important URLs
- **Let's Encrypt**: https://letsencrypt.org/
- **SSL Labs Test**: https://www.ssllabs.com/ssltest/
- **Mozilla SSL Config**: https://ssl-config.mozilla.org/
- **Certbot Docs**: https://certbot.eff.org/

---

## Support

For issues or questions:
1. Check the [Troubleshooting](#troubleshooting) section
2. Review the nginx logs: `docker compose --env-file .env.production -f docker/compose/docker-compose.yml logs nginx`
3. Test configuration: `docker compose --env-file .env.production -f docker/compose/docker-compose.yml exec nginx nginx -t`

---

**Security Score After HTTPS:** 100/100 ✅
**Last Updated:** 2025-12-29
