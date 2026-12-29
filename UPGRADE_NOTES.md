# Upgrade notes

## Must do before deploying
1. `pip install -r requirements.txt` (django-rest-passwordreset was removed).
2. Set `SECRET_KEY` in the environment — it is now **required** when `DEBUG=False`.
3. Set `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` (Gmail: use an App Password). Without
   `EMAIL_HOST_USER` emails print to the server console, which is why reset codes never arrived.
   Test with `python manage.py send_test_email you@example.com`.
4. `python manage.py makemigrations --check` then `python manage.py migrate`.
   New migrations: accounts 0007, schools 0003, classes 0006, results 0013.

## Behaviour changes
- Password reset is code based: POST `accounts/password/reset/` {email}, then
  `accounts/password/reset/confirm/` {email, code, password}.
- JWT access token lifetime is now configurable (default 120 minutes, refresh 30 days).
- Schools choose curricula (`education_systems`): Kenya CBC, Kenya High School,
  South Sudan Primary (P1–P8), South Sudan Secondary (S1–S4). Grading follows the class level.
  South Sudan grade bands are editable defaults — confirm them with your ministry's guidance.
- Student photo is mandatory at registration; other roles may add one later.
- Report cards show the school's name/logo in the header; "Pseudosphere" appears only in the footer.
  Report cards are now access-controlled (parent of the child, the student, or staff of the same school).

## Parent portal update (batch 2)
- New migration: `assignments/0006_assignmentattachment` (several files per homework). Run `python manage.py migrate`.
- Homework: POST `assignments/homework/` as multipart with repeated `files` fields (max 10, 10 MB each;
  PDF, Word, PowerPoint, Excel, text, images). Originals keep their file name. Download goes through
  `assignments/homework/<id>/attachments/<file_id>/download/` and is limited to the right school/parents.
- Student photos are now always returned as absolute URLs (`accounts/media.py`).
- Report card API adds `school`, `academic_coordinator`, `student.class_teacher`, `student.attendance`, `points`.
- New `notifiations/messages/unread-count/` endpoint; top-bar badges poll it every 30 seconds.

## Accountant / payments update (batch 3)
- New migration: `fees/0003_receipts_per_school` (receipt number now optional until a payment succeeds; per-school
  receipt sequence; `ReceiptDelivery` history). Placeholder "PENDING-…" numbers are cleared. Run `migrate`.
- M-Pesa callback no longer trusts the request body: success is confirmed with Safaricom's STK query and the amount
  is compared, otherwise the payment stays Pending (re-check with POST `fees/payments/<id>/verify/`). Repeated
  callbacks never create a second receipt.
- Receipts are issued only for successful payments, numbered per school (`R<schoolId>-000001`), and delivered to the
  parent (in-app + email). Resend: POST `fees/payments/<id>/send-receipt/`; history: GET `.../deliveries/`.
- `fees/payments/` lists successful payments by default; use `?status=pending|failed|all` for transaction history.
  Payments can no longer be edited or deleted through the API. Dashboards count successful payments only.
- Removed a debug print that wrote the M-Pesa password to the server log.
- Not done: server-generated PDF attachment (receipt PDFs are produced with the browser's Print / Save as PDF).

## School Admin / System Admin / Coordinator update (batch 4)

**Run after copying (in this order of concern):**
1. `python manage.py makemigrations --check` (should report nothing; if it proposes changes, review and commit them)
2. `python manage.py migrate` — new migrations: `schools 0004` (location, category, subscription, audit log, per-school payment config), `students 0011` (guardian phone), `fees 0003` (per-school receipts), `assignments 0006` (homework files), `classes 0007` (CBE grade levels).
3. `python manage.py test schools results` — tests were written but NOT run in the build environment.

**What changed**
- School registration now requires country, region, town, category, phone, address and ONE education system matching the country. The registration number is never typed by the applicant: it is generated when the System Admin approves.
- System Admin: pending list, View / Approve / Reject (reason required, confirmation dialogs), Suspend / Reactivate, extend subscription, record bank/cash payment, per-school counts, platform statistics with filters (country, status, system, registration dates). Every action is written to the school's audit log. New registrations notify all System Admins.
- Subscriptions: approval starts a trial (default 30 days). Active = full access; 14-day grace = read-only; after that blocked (data is kept). Existing approved schools were back-filled with a 60-day grace period by the migration.
- Platform subscription payment (`/api/schools/subscription/pay/`) uses the platform M-Pesa settings and only extends a subscription after Safaricom verifies the payment. School-fee M-Pesa uses each school's own settings (School settings page). South Sudan: manual recording only (no mobile-money integration was invented).
- School settings: registration number is read-only, education system shown read-only, town/photo added.
- Coordinator: "Print report cards" page prints a whole class (one A4 page per learner).
- Every non-root page now has a Back button; the active sidebar item uses a sidebar-toned highlight.

**Security notes**
- Per-school M-Pesa secrets are now encrypted at rest (Fernet, `schools/crypto.py`) and are write-only through the API. Optionally set `FIELD_ENCRYPTION_KEY` (a Fernet key: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`). Without it the key is derived from `SECRET_KEY`; if you change `SECRET_KEY` later, schools must re-enter their M-Pesa keys. `cryptography` must be in requirements.
- Set `SUBSCRIPTION_MPESA_CALLBACK_URL` (public HTTPS URL of `/api/schools/subscription/callback/`) and the platform M-Pesa keys in the environment.

## Final round
- **Bug fixed:** the app called `accounts/refresh/` but the server had no such route, so users were signed out when the access token expired. The route now exists.
- **Staff who are also parents:** a teacher/accountant/coordinator/admin with a linked child sees "Switch to parent portal" in the account menu (and "Switch to staff portal" back). Backed by `POST /api/accounts/switch-portal/` and an `active_role` token claim; the stored role never changes and data stays inside the user's school and linked children.
- **South Sudan:** school fees are recorded in cash by the accountant (receipts issue on recording); subscriptions are paid in cash and recorded by the System Admin ("Subscription -> Record bank / cash payment"). Online payment endpoints refuse South Sudan schools.
- New tests: `accounts/test_portal.py`, `schools/test_platform.py` (not run here).
