---
---

# Performance Testing Results
## snflwr.ai - Load Testing Report

**Date:** 2025-12-21
**Version:** v1.0 (Pre-Production)
**Database:** SQLite 3.x
**Python:** 3.11

---

## Executive Summary

These tests measured sign-up, sign-in and profiles on SQLite, with a stand-in for the tutor. **They say nothing about how many children can chat at once.** The graphics card sets that limit, and it is low: see the [Scaling Guide](SCALING_GUIDE.md#how-many-children-at-once).

- No request failed with 10 and with 50 users at once.
- Sign-up slowed from 0.3 to 2.2 seconds, because SQLite writes one thing at a time.

---

## Test Scenarios

### Test 1: Light Load (10 Concurrent Users)

**Setup:**
- 10 users registering, logging in, creating profiles, and chatting simultaneously
- Each user performs: 1 registration, 1 login, 1 profile creation, 1 profile fetch, 3 chat messages
- Total operations: 70 (10 register + 10 login + 10 create_profile + 10 get_profile + 30 chat)

**Results:**

| Operation | Requests | Success | Avg Time | P95 Time | P99 Time |
|-----------|----------|---------|----------|----------|----------|
| Registration | 10 | 100% | 335ms | 367ms | 367ms |
| Login | 10 | 100% | 206ms | 267ms | 267ms |
| Create Profile | 10 | 100% | 10ms | 47ms | 47ms |
| Get Profile | 10 | 100% | 2ms | 4ms | 4ms |
| Chat Message (no tutor) | 30 | 100% | 11ms | 11ms | 11ms |

**Assessment:**
- ✅ **EXCELLENT** - All operations fast and reliable
- ✅ Error Rate: 0.00%
- ✅ Test Duration: 1.67s
- ✅ Memory Usage: +3 MB

---

### Test 2: Heavy Load (50 Concurrent Users)

**Setup:**
- 50 users performing same operations simultaneously
- Total operations: 350 (50 register + 50 login + 50 create_profile + 50 get_profile + 150 chat)

**Results:**

| Operation | Requests | Success | Avg Time | P95 Time | P99 Time | Degradation |
|-----------|----------|---------|----------|----------|----------|-------------|
| Registration | 50 | 100% | 2200ms | 3565ms | 3697ms | **6.6x slower** |
| Login | 50 | 100% | 984ms | 2971ms | 3287ms | **4.8x slower** |
| Create Profile | 50 | 100% | 78ms | 655ms | 1038ms | 7.8x slower |
| Get Profile | 50 | 100% | 9ms | 48ms | 67ms | 4.5x slower |
| Chat Message (no tutor) | 150 | 100% | 11ms | 11ms | 15ms | **No degradation** |

**Assessment:**
- ✅ **STABLE** - 0% error rate, all operations successful
- ⚠️ **ACCEPTABLE** - Response times degraded but still usable
- ✅ Test Duration: 4.88s
- ✅ Memory Usage: +20 MB

---

## Performance Analysis

### Root Causes of Performance Degradation

1. **SQLite Write Locking**
   - SQLite uses database-level write locks
   - Only one write operation can occur at a time
   - Concurrent writes must queue sequentially
   - Impact: Registration and login (write-heavy) degrade significantly

2. **Argon2 Password Hashing**
   - Slow on purpose, so that stolen hashes are hard to crack
   - Each registration/login requires ~200-300ms of CPU time
   - Under concurrent load, CPU becomes bottleneck
   - Impact: Password operations (registration, login) are slowest

3. **Email Encryption**
   - Fernet encryption adds overhead to user creation
   - Minimal impact compared to password hashing
   - Impact: Small additional overhead on registration

### Operations That Scale Well

1. **Storing chat messages, without the tutor** (11ms avg, no degradation)
   - Read-heavy operation
   - SQLite handles concurrent reads excellently
   - No password hashing required

2. **Profile Retrieval** (9ms avg, minimal degradation)
   - Pure read operation
   - Scales well even under high load

3. **Profile Creation** (78ms avg, acceptable degradation)
   - Lighter write operation
   - No password hashing involved

---

## Optimization Opportunities

### Quick Wins (No Architecture Changes)

1. **Database Indexing**
   - Already implemented on email_hash, user_id, profile_id
   - ✅ Complete

2. **Connection Pooling**
   - Current: New connection per operation
   - Improvement: Reuse connections
   - Expected gain: 10-20% performance improvement
   - Effort: Low

3. **Async Password Hashing**
   - Current: Synchronous Argon2 hashing blocks thread
   - Improvement: Hash passwords in worker threads
   - Expected gain: 30-40% improvement under concurrent load
   - Effort: Medium

### Architecture Changes (Larger Effort)

1. **PostgreSQL Migration**
   - Eliminates database-level locking
   - Expected gain: 5-10x performance improvement for writes
   - Effort: High (migration, testing, deployment)
   - **Recommendation:** Implement for large deployments

2. **Redis Caching**
   - Cache session data, user info, profiles
   - Expected gain: 50-80% reduction in database queries
   - Effort: Medium
   - **Recommendation:** Implement if needed for very large deployments

3. **Horizontal Scaling**
   - Multiple application servers behind load balancer
   - Requires PostgreSQL (not SQLite)
   - Expected gain: Linear scaling with server count
   - Effort: High

---

## Performance Monitoring

### Key Metrics to Track in Production

1. **Response Times**
   - Registration: Target < 3s (P95)
   - Login: Target < 2s (P95)
   - Profile operations: Target < 500ms (P95)

2. **Error Rates**
   - Target: < 1% overall error rate
   - Alert threshold: > 5% error rate

3. **Database Performance**
   - Query duration
   - Lock wait time
   - Connection count

4. **System Resources**
   - CPU usage (alert if > 80%)
   - Memory usage (alert if > 90%)
   - Disk I/O

### Monitoring Tools

- Application logs: `/logs/snflwr_ai.log`
- Database monitoring: SQLite query logs
- System metrics: `htop`, `iotop`, `vmstat`
- Optional: Prometheus + Grafana for advanced monitoring

---

## Load Testing Commands

```bash
# Light load (10 users) - Quick validation
python tests/load/test_concurrent_users.py --users 10

# Medium load (50 users) - Production simulation
python tests/load/test_concurrent_users.py --heavy

# Heavy load (100 users) - Stress test
python tests/load/test_concurrent_users.py --stress

# Custom user count
python tests/load/test_concurrent_users.py --users 25
```

---

## Known Limitations

### SQLite Limitations

1. **Database Locking**
   - Write operations are serialized
   - No concurrent writes possible
   - Performance degrades linearly with concurrent users

2. **Network Deployment**
   - SQLite is file-based, not network-accessible
   - Cannot scale horizontally with SQLite
   - Must migrate to PostgreSQL for multi-server deployment

3. **Backup Complexity**
   - Live backups require careful coordination
   - File-based backups may catch database mid-write
   - Use SQLite `.backup` command or `VACUUM INTO`

### Application Limitations

1. **Password Hashing CPU Cost**
   - Argon2 is intentionally slow for security
   - Cannot significantly reduce without security impact
   - Consider async processing for large deployments

2. **Email Encryption Overhead**
   - Protects parents' addresses, and cannot be turned off
   - Minimal performance impact (< 10ms per operation)

---

## Performance Test History

| Date | Version | Test | Users | Error Rate | Avg Registration | Notes |
|------|---------|------|-------|------------|------------------|-------|
| 2025-12-21 | v1.0 | Initial | 10 | 33.33% | 315ms | **Database schema bug** |
| 2025-12-21 | v1.0 | Fixed | 10 | 0.00% | 335ms | Schema bug fixed ✅ |
| 2025-12-21 | v1.0 | Heavy | 50 | 0.00% | 2200ms | System stable under load ✅ |

---

## Conclusion

These tests ran in December 2025, on version 1.0 and one computer, and measured sign-up and sign-in, not tutoring. After a schema fault was fixed, no request failed with 10 and with 50 users at once. Sign-up slowed from 0.3 to 2.2 seconds.

Schools use PostgreSQL. How many students can chat at once depends on the graphics card, not on this: see the [Scaling Guide](SCALING_GUIDE.md). Run the tests on your own server before many people use it.

