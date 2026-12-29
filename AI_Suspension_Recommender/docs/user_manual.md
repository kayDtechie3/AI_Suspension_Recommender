# User Manual

## Role Quick-Start Guide
- **Administrator (`ADMIN`):** Complete the first-run setup form in `app.py`, then create staff accounts in **Settings**. Administrators manage infrastructure/users and cannot submit clinical approvals.
- **Clinical Pharmacist (`PHARMACIST`):** Manage and verify formulary products, import CSVs, register/view unmasked patients, execute recommendations, run standalone safety checks, approve/reject sessions in **Clinical Review**, and export clinical reports.
- **Prescribing Physician (`PHYSICIAN`):** Manage patients, run recommendations and safety checks, review and approve/reject sessions, and export clinical reports.
- **Pharmacy Technician (`TECHNICIAN`):** Register patients (masked views), add draft allergies/medications/conditions, prepare draft recommendation sessions, and run standalone checkers. Cannot approve/reject recommendations or modify verified formulary status.
- **Compliance Auditor (`AUDITOR`):** Read-only access to Dashboard, Clinical Review outcomes, Compliance Reports, and full Audit Logs.

## Standard Clinical Evaluation Workflow
1. Confirm patient profile and **Allergy Assessment Status** in **Patient Management**.
2. Open **Pharmaceutical Database** to verify product records exist (or load `DEMO` templates during development testing).
3. Open **Suspension Recommendation**, select patient, enter verified indication and optional formulation filters, then click **Run 12-Step Evaluation**.
4. Review **Ranked Candidates** and inspect any **Excluded by Hard Safety Gate** products.
5. Navigate to **Clinical Review**, inspect the snapshot and screening evidence, enter a documented rationale (min 10 chars), and submit **Approved by professional**, **Rejected by professional**, or **Requires additional information**.
6. Export authorized CSV or PDF summaries from **Reports** and inspect event trails in **Audit Logs**.
