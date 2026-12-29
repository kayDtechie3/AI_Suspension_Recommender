# Clinical Safety Limitations & Regulatory Obligations

## 1. Intended Use & Boundary
The **AI Suspension Recommender** is a decision-support software aid for **qualified healthcare professionals**. It must **never** be used as:
- An autonomous prescribing or ordering system.
- A diagnostic engine.
- A patient-specific dosage calculator (outside separately validated, authorized protocols).
- A substitute for pharmacist or physician clinical judgment.

## 2. Known Software & Data Limitations
1. **Demonstration Data Only:** Bundled files (`data/formulary_template.csv`, `data/interaction_template.csv`, `data/synthetic_patients.csv`, `data/allergen_synonyms.json`) contain synthetic demonstration data and are **not** verified clinical references.
2. **Unvalidated Ranking Weights:** Default baseline weights (`UNVALIDATED_DEV_DEFAULT_v1`) are placeholders awaiting formal review and sign-off by qualified clinical experts.
3. **Database Coverage Limits:** Screening accuracy is bounded by recorded patient histories and configured reference databases. Absent interactions emit `INTERACTION_DATA_INSUFFICIENT`; missing allergy or excipient data emits `INFORMATION_UNAVAILABLE`.
4. **Cross-Reactivity Limits:** Synonym matching covers only configured entries in `data/allergen_synonyms.json`. Rare cross-reactivities and unrecorded excipients cannot be guaranteed detected.
5. **Passing Tests ≠ Clinical Safety:** Automated Pytest results confirm software logic integrity against specifications, **not** therapeutic effectiveness or patient safety outcomes.

## 3. Pre-Deployment Regulatory Checklist (Nigeria & Institutional)
Before processing any real patient data in Nigeria:
- **Nigeria Data Protection Act (NDPA) 2023:** Establish lawful basis and consent records, complete a Data Protection Impact Assessment (DPIA) for sensitive health data, verify Data Protection Officer (DPO) / Nigeria Data Protection Commission (NDPC) registration duties, assess cross-border data transfer controls (especially if cloud servers reside outside Nigeria), and formalize 72-hour breach-notification procedures.
- **NAFDAC:** Confirm regulatory classification regarding Software as a Medical Device (SaMD) and source officially approved product labeling/excipient disclosures.
- **PCN / MDCN Governance:** Establish institutional SOPs ensuring every recommendation is independently reviewed and documented by a licensed pharmacist or physician.
- **Independent Clinical Validation:** Replace demo data with verified licensed references, calibrate/validate ranking weights, and conduct structured clinical acceptance testing before live use.
