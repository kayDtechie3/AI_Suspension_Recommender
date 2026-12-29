# Algorithm Documentation

## 1. 12-Step Safety-Gated Recommendation Algorithm

### Objective
Identify, safety-screen, explain, and rank eligible pharmaceutical suspension candidates without allowing ranking scores to override hard safety exclusions.

### Flowchart
```text
Input (patient_id, indication, constraints)
  -> Validate Completeness (halt if missing required info)
  -> Retrieve Active Suspensions
  -> Eligibility Filter (indication + form + route)
  -> Screen: Allergy (4-state) + Contraindication (ABS/REL) + Drug Interactions
  -> Hard Safety Gate:
       CONFIRMED allergy OR ABSOLUTE CI  --> EXCLUDED (rank=None, score=None)
       POTENTIAL / INFO_UNAVAIL / RELATIVE CI / Interaction / Demo --> FLAGGED
       Otherwise --> ELIGIBLE
  -> Rank ONLY non-excluded candidates (ELIGIBLE before FLAGGED, then score desc)
  -> Generate Structured Explanations + Evidence References
  -> Persist as 'Pending review' + Require Professional Sign-Off
```

### Pseudocode
```text
FUNCTION recommend(request, db):
    validate(request.indication, patient exists & active, optional allergy gate)
    IF missing: RAISE MissingClinicalInfoError

    candidates = query_active_products(include_demo=request.include_demo)
    FOR product IN candidates:
        ind_match = match_indication(request.indication, product)
        IF ind_match is None OR violates_form_or_route(product, request):
            CONTINUE
        allergy = safety_checker.evaluate(patient, product)
        ci      = contraindication_checker.evaluate(patient.conditions, product.ci)
        inter   = interaction_checker.evaluate(product.api, patient.medications)

        IF allergy.is_hard_exclusion OR ci.is_hard_exclusion:
            status = EXCLUDED; score = None; breakdown = None
        ELSE:
            status = FLAGGED IF any warning/data_gap/unverified/demo ELSE ELIGIBLE
            score, breakdown = ranker.score(features(product, ind_match, allergy, ci, inter))

        explanation = explainer.build(...)
        append evaluation

    sort ranked by (0 if ELIGIBLE else 1, -score, product_code)
    assign rank_position = 1..N (excluded keep rank_position = None)
    RETURN output
```

### Mathematical Formulation (Deterministic Weighted Ranker)
For every non-excluded candidate $p$ and request context $c$:

$$S(p, c) = \sum_{k=1}^{5} w_k \cdot f_k(p, c), \quad w_k \ge 0, \quad \sum_{k=1}^{5} w_k = 1$$

Default development weights (flagged `UNVALIDATED_DEV_DEFAULT_v1` in `config/settings.py`):
- `indication_match`: $0.25$
- `verification_freshness`: $0.20$
- `formulation_suitability`: $0.20$
- `data_completeness`: $0.15$
- `safety_clearance`: $0.20$

### Experimental Hybrid TF-IDF Cosine Similarity Hook
`TFIDFCosineSimilarityRanker` blends the deterministic score with Scikit-learn TF-IDF cosine similarity:

$$\text{sim}(\mathbf{q}, \mathbf{d}_p) = \frac{\mathbf{q} \cdot \mathbf{d}_p}{\|\mathbf{q}\|_2 \|\mathbf{d}_p\|_2}, \quad S_{\text{hybrid}} = (1 - \alpha) S + \alpha \cdot \text{sim}$$

This hook is **not enabled by default** and must only be activated after prospective evaluation against clinician-labeled benchmarks.

## 2. Allergy Precedence Rule
`CONFIRMED_INGREDIENT_MATCH` (3) > `POTENTIAL_INGREDIENT_MATCH` (2) > `INFORMATION_UNAVAILABLE` (1) > `NO_DOCUMENTED_MATCH` (0).

## 3. Limitations & Validation Methodology
- Cannot detect unrecorded patient allergies, OTC drugs, or missing synonym entries.
- Development weights are placeholders requiring clinical-expert sign-off before production (`settings.weights_clinically_validated = True`).
- Validate algorithm updates using unit tests, golden-file regression tests, and blinded pharmacist concordance studies.
