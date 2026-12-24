---
---

# Admin Account Bootstrap Guide
## Creating the First Admin Account

**Last Updated:** 2026-12-24
**Required for:** Initial deployment

---

## Overview

The admin bootstrap script makes one adult the administrator of the chat page (Open WebUI) and of the admin page (`/admin`), with one email and password. Run it before anyone opens the chat page: Open WebUI makes the first account created there its administrator, whoever that is.

Students cannot be added until the chat page has an administrator.

You do not need the script at home, where `./deploy.sh` asks for the owner's account, or on Kubernetes, where the chat page creates its administrator from the `open-webui-admin` secret.

**Features:**
- ✅ Interactive or command-line mode
- ✅ Argon2 password hashing
- ✅ Email encryption (Fernet, with a hash to look it up)
- ✅ Password strength validation
- ✅ Creates nothing unless the chat page confirms the administrator
- ✅ Safe to run again with the same email and password
- ✅ Login verification
- ✅ Comprehensive error handling

---

## Quick Start

### Interactive Mode (Recommended)

```bash
# School stack (Docker Compose): run it inside the API container
docker exec -it -u snflwr snflwr-api python scripts/bootstrap_admin.py

# Without Docker
python scripts/bootstrap_admin.py
```

**The script will prompt you for:**
1. Admin display name (default: "System Administrator")
2. Admin email address (with validation)
3. Admin password (with strength requirements)
4. Password confirmation
5. Final confirmation before creation

### Example Interactive Session

```
======================================================================
snflwr.ai - Admin Account Bootstrap
======================================================================

This creates one administrator for the chat page and the admin page.
They can then add students on the admin page.

Admin Name:
Enter admin display name [System Administrator]: John Doe

Admin Email:
Enter admin email address: admin@school.edu

Admin Password:
Requirements: 8+ chars, uppercase, lowercase, number, special char
Enter admin password: ********
Confirm admin password: ********

======================================================================
Confirm Admin Account Creation
======================================================================
Name:  John Doe
Email: admin@school.edu
Role:  admin

Create this admin account? (yes/no): yes

======================================================================
Creating admin account...
✓ Admin account ready: 2acef673-8bc5-489f-9c84-1503d972ca06
✓ Admin login verified

======================================================================
Admin Account Ready
======================================================================
User ID: 2acef673-8bc5-489f-9c84-1503d972ca06
Email:   (the email address entered above)
Name:    John Doe

Sign in to the chat page and the admin panel with these credentials.
Admin panel: http://localhost:8000/admin
```

---

## Command-Line Mode

For automated deployments or scripts:

```bash
# Non-interactive mode (requires all parameters)
python scripts/bootstrap_admin.py \
    --email admin@school.edu \
    --password "SecurePass123!" \
    --name "System Administrator" \
    --non-interactive
```

**⚠️ Security Warning:**
- Passwords on command line may be visible in shell history
- Use interactive mode when possible
- Clear history after use: `history -c`

---

## Password Requirements

The script enforces strong password requirements:

✅ **Minimum 8 characters**
✅ **At least one uppercase letter** (A-Z)
✅ **At least one lowercase letter** (a-z)
✅ **At least one number** (0-9)
✅ **At least one special character** (!@#$%^&*(),.?":{}|<>)

**Good Password Examples:**
- `Admin2024!Pass`
- `SecureK12#2024`
- `Snflwr@Admin1`

**Bad Password Examples:**
- `password` ❌ (no uppercase, number, special char)
- `PASSWORD123` ❌ (no lowercase, special char)
- `Pass123` ❌ (too short, no special char)
- `Admin123` ❌ (no special char)

---

## What Happens During Bootstrap?

### 1. Email Processing
```
admin@school.edu
    ↓
SHA-256 Hash (for lookup)
    ↓
Fernet Encryption (for storage)
    ↓
Database
```

**Why encrypt emails?**
- Protects parents' and administrators' addresses
- Data breach mitigation
- Privacy best practice

### 2. Password Processing
```
SecurePass123!
    ↓
Argon2id Hashing
    ↓
Hash includes: salt + memory cost + time cost + parallelism
    ↓
Database
```

**Why Argon2?**
- Winner of Password Hashing Competition
- Resistant to GPU/ASIC attacks
- Configurable resource costs
- Industry best practice

### 3. Account Creation
```sql
INSERT INTO users (
    user_id,           -- admin_a1b2c3d4e5f6g7h8
    email_hash,        -- SHA-256 hash for lookup
    encrypted_email,   -- Fernet encrypted storage
    password_hash,     -- Argon2 hash
    salt,              -- Empty (Argon2 includes salt in hash)
    role,              -- 'admin'
    name,              -- Display name
    created_at,        -- ISO timestamp
    is_active,         -- 1 (active)
    email_notifications_enabled  -- 1 (enabled)
) VALUES (...)
```

### 4. Verification
- Attempt login with credentials
- Verify role is 'admin'
- Logout test session
- Confirm all operations successful

---

## If a student became an administrator

**Who has to check:** a school that imported a roster, or added a student with a chat login, with version 1.1.0 or older and before an adult had made an account on the chat page. The first student then became the chat page's administrator, and the import refused the others with error 403.

**What that student could do with the roster password:** open the list of users, the settings and an export of all chats on the chat page, and sign in to `/admin`. Newer versions refuse `/admin` and the parent dashboard to a student's account, but the chat page follows its own roles until you repair them.

### 1. Look for a student among the administrators

```bash
docker exec snflwr-db psql -U snflwr -d openwebui -c \
  "SELECT name, email, role, to_timestamp(created_at) AS created FROM \"user\" WHERE role = 'admin'"
```

If every address belongs to an adult, you are done. Otherwise see whether the student opened `/admin`. Each row is a student who did:

```bash
docker exec snflwr-db psql -U snflwr -d snflwr_db -c \
  "SELECT a.parent_id AS account, a.created_at, a.last_login FROM accounts a
   JOIN child_profiles c ON c.owui_user_id = a.parent_id AND c.parent_id <> a.parent_id"
```

### 2. Make an adult the administrator

Do not delete the student first: the chat page keeps its first account, and the student would stay its administrator.

1. On the chat page, sign in as the student with the roster password.
2. Open **Admin Panel**, **Users**, add the adult with the role **Admin**, and sign out. Use the email and password of your `/admin` account.
3. On the server, replace the two addresses in the first line and run this. The student becomes an ordinary user, keeps their chats, and can no longer be an administrator:

```bash
docker exec -i snflwr-frontend python - TEACHER@SCHOOL.ORG STUDENT@SCHOOL.ORG <<'PY'
import asyncio, sys
from open_webui.models.users import Users

async def swap(adult_email, student_email):
    adult = await Users.get_user_by_email(adult_email)
    student = await Users.get_user_by_email(student_email)
    assert adult and adult.role == "admin", "the adult is not an administrator yet"
    assert student and student.id != adult.id, "there is no such student"
    # The oldest account is the one that nobody else can change.
    await Users.update_user_by_id(adult.id, {"created_at": 0})
    await Users.update_user_by_id(student.id, {"role": "user"})
    print("DONE:", student_email, "is an ordinary user")

asyncio.run(swap(*sys.argv[1:]))
PY
```

4. Run `scripts/bootstrap_admin.py` with the adult's email and password. It should answer that the account is ready.
5. Sign in to `/admin` again and import the students who were refused.

At home the same steps work. Leave out `docker exec snflwr-db` and look at the list under **Admin Panel**, **Users** instead.

### 3. Close what was open

- Give every student a password of their own: in `/admin`, under **Students**, choose **New Passwords** for **All students**, and hand out the slips. Until then every student can sign in with the roster password as any other.
- On the chat page, look at **Admin Panel**, **Settings** for changes you did not make, and at **Users** for accounts you do not know.
- If the student opened `/admin`, look at the **System Log** there for what was done with the account from step 1.
- An export of chats leaves no trace on the chat page. If someone other than you may have used the account, treat the chats and email addresses on it as seen, and follow your school's rules for telling parents.

---

## Troubleshooting

### "The chat page already has accounts, and this email and password are not those of its administrator"

Someone made the first account on the chat page before the script ran. Use that person's email and password if they are an adult who should manage snflwr.ai. If it is a student, see [above](#if-a-student-became-an-administrator).

### A student has the oldest account

The chat page lets nobody else change its oldest account, whatever its role. **New Passwords** says so when that account is a student's. Make an adult's account the oldest: run the command of step 3 under [Make an adult the administrator](#2-make-an-adult-the-administrator), with the address of the chat page's administrator and the student's. Then make the new password again.

### "This admin exists already, with another password"

Use the password that you sign in to `/admin` with.

### "Password validation failed"

**Problem:** Password doesn't meet strength requirements

**Solution:** Ensure password has:
- At least 8 characters
- One uppercase, lowercase, number, special char

**Test password strength:**
```python
import re

def check_password(pwd):
    checks = {
        'Length (8+)': len(pwd) >= 8,
        'Uppercase': bool(re.search(r'[A-Z]', pwd)),
        'Lowercase': bool(re.search(r'[a-z]', pwd)),
        'Number': bool(re.search(r'[0-9]', pwd)),
        'Special': bool(re.search(r'[!@#$%^&*(),.?":{}|<>]', pwd))
    }

    for check, passed in checks.items():
        print(f"{'✓' if passed else '✗'} {check}")

check_password("YourPassword123!")
```

### "Database not initialized"

**Problem:** Database tables don't exist

**Solution:**
```bash
# Initialize database first
python database/init_db.py

# Then run bootstrap
python scripts/bootstrap_admin.py
```

### "Login verification failed"

**Problem:** Account created but can't login

**Possible Causes:**
1. Password not saved correctly
2. Email encryption issue
3. Session management issue

**Debug:**
```bash
# Check if account exists
python << 'EOF'
from storage.database import db_manager
result = db_manager.execute_query("SELECT * FROM users WHERE role = 'admin'")
print(f"Found {len(result)} admin(s)")
for admin in result:
    print(f"  - {admin['user_id']}")
EOF

# Try manual login via API
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@school.edu","password":"YourPassword"}'
```

---

## Multiple Admins

### Creating Additional Admins

Add them on the chat page, not with the script:

1. Sign in to the chat page as an administrator.
2. Open **Admin Panel**, **Users**, and add the adult with the role **Admin**.
3. They sign in to `/admin` with the same email and password.

### Checking Existing Admins

```bash
# Count admins
python << 'EOF'
from storage.database import db_manager
result = db_manager.execute_query("SELECT COUNT(*) as count FROM users WHERE role = 'admin'")
print(f"Total admins: {result[0]['count']}")
EOF

# List admins
python << 'EOF'
from storage.database import db_manager
from core.email_crypto import get_email_crypto

email_crypto = get_email_crypto()
admins = db_manager.execute_query("SELECT * FROM users WHERE role = 'admin'")

for admin in admins:
    email = email_crypto.decrypt_email(admin['encrypted_email'])
    print(f"Admin: {admin['name']} ({email}) - Created: {admin['created_at']}")
EOF
```

---

## Security Best Practices

### ✅ DO

- Run bootstrap script on the server (not remotely)
- Use strong, unique passwords
- Store admin credentials in password manager
- Use interactive mode when possible
- Verify login after creation
- Enable 2FA for admin accounts (if available)
- Rotate admin passwords periodically

### ❌ DON'T

- Share admin credentials
- Use weak passwords
- Hardcode credentials in scripts
- Store passwords in plain text
- Use same password across environments
- Leave default admin accounts active

### Password Management

**Generate secure passwords:**
```bash
# Option 1: OpenSSL
openssl rand -base64 24

# Option 2: Python
python -c 'import secrets; print(secrets.token_urlsafe(24))'

# Option 3: pwgen (if installed)
pwgen 24 1
```

### Backup Encryption Key

**⚠️ CRITICAL:** Backup the encryption key or you'll lose access to encrypted emails

```bash
# View current encryption key
grep ENCRYPTION_KEY .env.production

# Backup (encrypt this file!)
cp .env.production /secure/backup/location/

# Store in password manager or encrypted vault
```

---

## Testing the Bootstrap Script

### Test in Development

```bash
# 1. Backup database
cp ~/.local/share/snflwr_ai/snflwr.db ~/snflwr_backup.db

# 2. Run bootstrap
python scripts/bootstrap_admin.py

# 3. Test login
python << 'EOF'
from core.authentication import auth_manager
success, session, error = auth_manager.login('admin@test.com', 'YourPassword123!')
print(f"Login: {'✓ Success' if success else '✗ Failed - ' + error}")
if session:
    print(f"Role: {session.role}")
    auth_manager.logout(session.session_id)
EOF

# 4. Restore if needed
mv ~/snflwr_backup.db ~/.local/share/snflwr_ai/snflwr.db
```

### Automated Testing

```bash
# Create test admin (non-interactive)
python scripts/bootstrap_admin.py \
    --email "test_admin@example.com" \
    --password "TestAdmin123!" \
    --name "Test Admin" \
    --non-interactive

# Verify creation
python << 'EOF'
from storage.database import db_manager
result = db_manager.execute_query(
    "SELECT user_id FROM users WHERE role = 'admin' AND name = 'Test Admin'"
)
print("✓ Test admin created" if result else "✗ Test admin not found")
EOF

# Clean up
python << 'EOF'
from storage.database import db_manager
from core.email_crypto import get_email_crypto

email_crypto = get_email_crypto()
email_hash, _ = email_crypto.prepare_email_for_storage("test_admin@example.com")

db_manager.execute_write("DELETE FROM users WHERE email_hash = ?", (email_hash,))
print("✓ Test admin deleted")
EOF
```

---

## Integration with Deployment

### Docker Deployment

The chat page has to be running, so do not put the script in the API container's start command. Run it once the stack is up:

```bash
docker exec -it -u snflwr snflwr-api python scripts/bootstrap_admin.py
```

### Kubernetes Deployment

Nothing to run. The chat page creates its administrator on its first start, from the `open-webui-admin` secret, and that account opens `/admin` too. See [snflwr.ai on Kubernetes](../../enterprise/k8s/README.md).

---

## FAQ

**Q: Can I run bootstrap multiple times?**
A: Yes, with the same email and password. It adds what is missing and changes nothing else.

**Q: What if I forget the admin password?**
A: You can reset it manually in the database or create a new admin account.

**Q: Can I delete admin accounts?**
A: Not in snflwr.ai. The admin dashboard refuses to delete an administrator's account, and so does **Settings > Delete Account** in the parent dashboard.

**Q: Is the email really encrypted?**
A: Yes, using Fernet (AES-128-CBC) with HMAC authentication. Check `core/email_crypto.py`.

**Q: Can I change the email after creation?**
A: Yes, in the dashboard's settings, with a code that is sent to the new address. This needs email to be set up.

**Q: What happens to the test session in verification?**
A: It's immediately logged out after verification. No active sessions remain.

**Q: Can students access the bootstrap script?**
A: No, the script only runs on the server with direct database access.

---

## Next Steps

After creating the admin account:

1. **Login to admin panel**
   - URL: http://localhost:8000/admin (or your domain)
   - Use credentials from bootstrap

2. **Create parent accounts**
   - Admin Panel → Users → Create User
   - Set role to "parent"
   - Parents will create their own child profiles

3. **Configure system settings**
   - Review safety filter thresholds
   - Configure email notification templates
   - Set up monitoring and alerts

4. **Test the system**
   - Create test parent account
   - Create test child profile
   - Send test chat messages
   - Verify safety alerts

5. **Document credentials**
   - Store admin credentials securely
   - Share with authorized personnel only
   - Set up password rotation schedule

Admin account is ready!
