Captured by `scripts/capture_examples.py` from a real uvicorn server on a freshly seeded database, on port 8765 (the server's default port is 8000). `$TOKEN` stands for the `access_token` returned by the login call above it; long lists are cut to two items.

**Health check (no auth)**

```bash
curl -s http://127.0.0.1:8765/health
```

```text
HTTP 200
{
  "status": "ok",
  "database": "ok"
}
```

**Register a new member (role is always member)**

```bash
curl -s -X POST http://127.0.0.1:8765/auth/register -H 'Content-Type: application/json' -d '{"email": "New.Reader@example.org", "full_name": "New Reader", "password": "a-long-password"}'
```

```text
HTTP 201
{
  "id": 13,
  "email": "new.reader@example.org",
  "full_name": "New Reader",
  "role": "member",
  "is_active": true,
  "created_at": "2026-12-10T23:00:28.066364Z"
}
```

**Wrong password: same 401 as an unknown email**

```bash
curl -s -X POST http://127.0.0.1:8765/auth/login -d 'username=member01@libraryhub.example.org' -d 'password=wrong'
```

```text
HTTP 401
{
  "detail": "incorrect email or password"
}
```

**Log in as new.reader (OAuth2 password form, username = email)**

```bash
curl -s -X POST http://127.0.0.1:8765/auth/login -d 'username=new.reader@example.org' -d 'password=a-long-password'
```

```text
HTTP 200
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5...(truncated)",
  "token_type": "bearer",
  "expires_in": 3600
}
```

**Search the catalogue**

```bash
curl -s -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8765/books?q=steinbeck&sort=year'
```

```text
HTTP 200
{
  "items": [
    {
      "id": 15,
      "isbn": "9798768426842",
      "title": "Of Mice and Men",
      "author": "John Steinbeck",
      "category": "Fiction",
      "published_year": 1937,
      "description": "Sample catalogue record for Of Mice and Men.",
      "created_at": "2026-10-26T00:00:00Z",
      "copies_total": 2,
      "copies_available": 2
    },
    {
      "id": 16,
      "isbn": "9798563212237",
      "title": "The Grapes of Wrath",
      "author": "John Steinbeck",
      "category": "Fiction",
      "published_year": 1939,
      "description": "Sample catalogue record for The Grapes of Wrath.",
      "created_at": "2026-10-26T00:00:00Z",
      "copies_total": 2,
      "copies_available": 1
    }
  ],
  "total": 2,
  "limit": 20,
  "offset": 0
}
```

**Only books with a copy on the shelf, newest first, page of 2**

```bash
curl -s -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8765/books?available_only=true&sort=year&order=desc&limit=2'
```

```text
HTTP 200
{
  "items": [
    {
      "id": 33,
      "isbn": "9798972997527",
      "title": "Sapiens",
      "author": "Yuval Noah Harari",
      "category": "History",
      "published_year": 2011,
      "description": "Sample catalogue record for Sapiens.",
      "created_at": "2026-10-26T00:00:00Z",
      "copies_total": 3,
      "copies_available": 2
    },
    {
      "id": 20,
      "isbn": "9798031372159",
      "title": "The Road",
      "author": "Cormac McCarthy",
      "category": "Fiction",
      "published_year": 2006,
      "description": "Sample catalogue record for The Road.",
      "created_at": "2026-10-26T00:00:00Z",
      "copies_total": 3,
      "copies_available": 2
    }
  ],
  "total": 29,
  "limit": 2,
  "offset": 0
}
```

**Borrow a book**

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' http://127.0.0.1:8765/loans -d '{"book_id": 33}'
```

```text
HTTP 201
{
  "id": 75,
  "copy_id": 62,
  "barcode": "LH-00033-002",
  "book_id": 33,
  "book_title": "Sapiens",
  "user_id": 13,
  "borrowed_at": "2026-12-10T23:00:28.542289Z",
  "due_at": "2026-12-24T23:00:28.542289Z",
  "returned_at": null,
  "renewals": 0,
  "renewals_left": 2,
  "is_overdue": false
}
```

**Renew it**

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/loans/75/renew
```

```text
HTTP 200
{
  "id": 75,
  "copy_id": 62,
  "barcode": "LH-00033-002",
  "book_id": 33,
  "book_title": "Sapiens",
  "user_id": 13,
  "borrowed_at": "2026-12-10T23:00:28.542289Z",
  "due_at": "2027-01-07T23:00:28.542289Z",
  "returned_at": null,
  "renewals": 1,
  "renewals_left": 1,
  "is_overdue": false
}
```

**Borrowing the same book again is refused**

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' http://127.0.0.1:8765/loans -d '{"book_id": 33}'
```

```text
HTTP 409
{
  "detail": "you already have a copy of this book on loan"
}
```

**Members cannot read reports (403)**

```bash
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/reports/summary
```

```text
HTTP 403
{
  "detail": "librarian or admin role required"
}
```

**Validation error format**

```bash
curl -s -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8765/books?limit=500'
```

```text
HTTP 422
{
  "detail": "invalid request",
  "errors": [
    {
      "field": "query.limit",
      "message": "Input should be less than or equal to 100"
    }
  ]
}
```

**Log in as member01 (OAuth2 password form, username = email)**

```bash
curl -s -X POST http://127.0.0.1:8765/auth/login -d 'username=member01@libraryhub.example.org' -d 'password=libraryhub-demo'
```

```text
HTTP 200
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5...(truncated)",
  "token_type": "bearer",
  "expires_in": 3600
}
```

**A seeded member's fines (from the simulated history)**

```bash
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/fines
```

```text
HTTP 200
{
  "items": [
    {
      "id": 2,
      "loan_id": 16,
      "user_id": 4,
      "amount_cents": 25,
      "days_overdue": 1,
      "status": "paid",
      "created_at": "2026-12-02T09:00:00Z",
      "paid_at": "2026-12-02T17:00:00Z",
      "waived_at": null
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

**Log in as librarian1 (OAuth2 password form, username = email)**

```bash
curl -s -X POST http://127.0.0.1:8765/auth/login -d 'username=librarian1@libraryhub.example.org' -d 'password=libraryhub-demo'
```

```text
HTTP 200
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5...(truncated)",
  "token_type": "bearer",
  "expires_in": 3600
}
```

**Library summary (staff)**

```bash
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/reports/summary
```

```text
HTTP 200
{
  "books": 35,
  "copies": {
    "available": 51,
    "on_loan": 18,
    "held": 1,
    "maintenance": 0,
    "lost": 0
  },
  "users": {
    "member": 10,
    "librarian": 2,
    "admin": 1
  },
  "loans_total": 75,
  "loans_active": 18,
  "loans_overdue": 4,
  "holds_waiting": 2,
  "holds_ready": 1,
  "fines_unpaid_cents": 550,
  "fines_paid_cents": 25,
  "fines_waived_cents": 0
}
```

**Most borrowed in the last 30 days (staff)**

```bash
curl -s -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8765/reports/popular?days=30&limit=3'
```

```text
HTTP 200
{
  "days": 30,
  "items": [
    {
      "book_id": 33,
      "title": "Sapiens",
      "author": "Yuval Noah Harari",
      "loans": 4
    },
    {
      "book_id": 28,
      "title": "Structure and Interpretation of Computer Programs",
      "author": "Harold Abelson and Gerald Jay Sussman",
      "loans": 3
    },
    "... 1 more items cut from this example"
  ]
}
```

**Hold queue (staff view of waiting holds)**

```bash
curl -s -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8765/holds?status=waiting'
```

```text
HTTP 200
{
  "items": [
    {
      "id": 19,
      "book_id": 32,
      "book_title": "Thinking, Fast and Slow",
      "user_id": 11,
      "status": "waiting",
      "position": 2,
      "created_at": "2026-12-07T13:30:00Z",
      "ready_at": null,
      "expires_at": null,
      "copy_id": null,
      "barcode": null
    },
    {
      "id": 17,
      "book_id": 32,
      "book_title": "Thinking, Fast and Slow",
      "user_id": 9,
      "status": "waiting",
      "position": 1,
      "created_at": "2026-12-05T12:30:00Z",
      "ready_at": null,
      "expires_at": null,
      "copy_id": null,
      "barcode": null
    }
  ],
  "total": 2,
  "limit": 20,
  "offset": 0
}
```
