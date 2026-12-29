"""Optional, strictly guarded AI Pharmaceutical Assistant (Module 10).

Operates safely in deterministic verified-reference lookup mode without external
LLM dependencies. Refuses diagnostic, prescribing, and patient-specific dosing
requests and explicitly acknowledges when reference evidence is unavailable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from sqlalchemy import or_, select

from database.database_manager import DatabaseManager
from database.models import PharmaceuticalProduct
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext
from utils.security import normalize_text
from utils.validators import AuditOutcome

_PROHIBITED_INTENT_RE = re.compile(
    r"\b(diagnos(e|is|ing)|prescrib(e|ing)|what dose|how many ml|calculate dose|"
    r"mg\s*/\s*kg|give this patient|should i treat|recommended dose|dosage for)\b",
    re.IGNORECASE,
)

# Curated pharmaceutical terminology & schema field explanations.
PHARM_GLOSSARY: Dict[str, tuple[str, str]] = {
    "excipient": (
        "An excipient is an inactive ingredient included in a pharmaceutical suspension "
        "(such as a suspending agent, preservative like sodium benzoate, sweetener like "
        "sucrose or sorbitol, buffer, or flavouring) to maintain stability, palatability, "
        "or uniformity. Excipients can still trigger allergies or intolerances.",
        "Internal Pharmaceutical Informatics Glossary",
    ),
    "suspension": (
        "A pharmaceutical suspension is a biphasic liquid preparation consisting of finely "
        "divided insoluble solid active pharmaceutical ingredient (API) particles dispersed "
        "uniformly throughout a liquid vehicle. Label instructions typically highlight "
        "shaking before use and storage conditions.",
        "Internal Pharmaceutical Informatics Glossary",
    ),
    "api": (
        "Active Pharmaceutical Ingredient (API) is the biologically active chemical substance "
        "in a pharmaceutical product responsible for its intended pharmacological effect.",
        "Internal Pharmaceutical Informatics Glossary",
    ),
    "hard safety gate": (
        "A Hard Safety Gate is a non-overridable deterministic rule inside the recommendation "
        "engine. Products triggering a confirmed allergy match or absolute contraindication "
        "are EXCLUDED before ranking and cannot be promoted by any score or ML model.",
        "System Architecture Specification v1.0",
    ),
    "information_unavailable": (
        "INFORMATION_UNAVAILABLE indicates that patient allergy documentation is missing "
        "(UNKNOWN) or product excipient data is incomplete. The system never treats missing "
        "safety information as proof that a product is safe.",
        "System Safety Specification v1.0",
    ),
    "interaction_data_insufficient": (
        "INTERACTION_DATA_INSUFFICIENT warns that a medication pair is absent from the "
        "configured drug interaction database. Clinicians must consult a verified external "
        "clinical reference rather than assuming no interaction exists.",
        "System Safety Specification v1.0",
    ),
    "verification_status": (
        "Indicates record provenance: 'verified' means reviewed against an approved reference "
        "by an authorized pharmacist; 'unverified' means imported/draft awaiting review; "
        "'demo' marks synthetic development records that must never be used for patient care.",
        "Database Documentation v1.0",
    ),
    "preservative": (
        "Preservatives (e.g., parabens, sodium benzoate) inhibit microbial growth in multi-dose "
        "oral suspensions and are screened separately during allergy checking because some "
        "patients have documented excipient sensitivities.",
        "Internal Pharmaceutical Informatics Glossary",
    ),
    "reconstitution": (
        "Powders for oral suspension require adding a specified volume of potable/purified "
        "water prior to use and typically carry a shortened post-reconstitution shelf life.",
        "Internal Pharmaceutical Informatics Glossary",
    ),
}


@dataclass
class AssistantResponse:
    """Cited, boundary-enforced answer returned by the assistant."""

    answer: str
    category: str  # REFUSED_BOUNDARY | GLOSSARY | PRODUCT_LOOKUP | INSUFFICIENT_EVIDENCE
    sources: List[str] = field(default_factory=list)
    mode: str = "deterministic_local_reference"


class PharmaceuticalAssistant:
    """Explains formulation terms, DB fields, and stored product records with citations."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        auth_service: AuthenticationService,
        audit_logger: AuditLogger,
    ) -> None:
        self._db = db_manager
        self._auth = auth_service
        self._audit = audit_logger

    def ask(
        self,
        question: str,
        actor: SessionContext,
    ) -> AssistantResponse:
        """Answer a pharmaceutical terminology or verified-record question safely."""
        active_actor = self._auth.require_permission(
            actor, "ai_assistant:use", entity_type="ai_assistant"
        )
        cleaned = (question or "").strip()
        if not cleaned:
            return AssistantResponse(
                answer="Please enter a question about suspension terminology, product fields, or a stored product record.",
                category="INSUFFICIENT_EVIDENCE",
            )

        if _PROHIBITED_INTENT_RE.search(cleaned):
            response = AssistantResponse(
                answer=(
                    "I cannot diagnose medical conditions, prescribe medications, or calculate "
                    "patient-specific doses. Please consult an approved clinical protocol and "
                    "a qualified pharmacist or physician."
                ),
                category="REFUSED_BOUNDARY",
                sources=["Clinical Safety Boundary Policy"],
            )
            self._log_query(active_actor, response)
            return response

        q_norm = normalize_text(cleaned)

        # 1. Check curated glossary / schema fields.
        hits: List[str] = []
        sources: List[str] = []
        for term, (definition, src) in PHARM_GLOSSARY.items():
            if normalize_text(term) in q_norm:
                hits.append(f"**{term.upper()}**: {definition}")
                sources.append(src)
        if hits:
            response = AssistantResponse(
                answer="\n\n".join(hits),
                category="GLOSSARY",
                sources=list(dict.fromkeys(sources)),
            )
            self._log_query(active_actor, response)
            return response

        # 2. Check stored pharmaceutical products matching query keywords.
        keywords = [tok for tok in q_norm.split() if len(tok) >= 4]
        matched_products: List[PharmaceuticalProduct] = []
        if keywords:
            with self._db.session() as db_session:
                filters = []
                for kw in keywords[:5]:
                    pattern = f"%{kw}%"
                    filters.extend(
                        [
                            PharmaceuticalProduct.generic_name.ilike(pattern),
                            PharmaceuticalProduct.brand_name.ilike(pattern),
                            PharmaceuticalProduct.api_name.ilike(pattern),
                            PharmaceuticalProduct.product_code.ilike(pattern),
                        ]
                    )
                stmt = select(PharmaceuticalProduct).where(or_(*filters)).limit(3)
                matched_products = list(db_session.scalars(stmt).all())

        if matched_products:
            lines: List[str] = []
            refs: List[str] = []
            for p in matched_products:
                badge = f"[{p.verification_status.upper()}]"
                lines.append(
                    f"**{p.generic_name}** ({p.brand_name}, code `{p.product_code}`) {badge}: "
                    f"API={p.api_name}; Category={p.pharmaceutical_category}; "
                    f"Form={p.dosage_form}; Route={p.route_of_administration}; "
                    f"Strength={p.strength}; Excipients complete={'Yes' if p.excipient_data_complete else 'No'}."
                )
                if p.reference_source:
                    refs.append(p.reference_source)
                else:
                    refs.append(f"Database record {p.product_code} (no reference listed)")
            response = AssistantResponse(
                answer="\n\n".join(lines),
                category="PRODUCT_LOOKUP",
                sources=list(dict.fromkeys(refs)),
            )
            self._log_query(active_actor, response)
            return response

        # 3. Honest limitation response when no verified evidence exists.
        response = AssistantResponse(
            answer=(
                "I do not have sufficient verified evidence in the configured reference store "
                "to answer this question. No external unverified medical facts were generated. "
                "Try asking about formulation terminology (e.g., excipient, suspension, "
                "verification_status, Hard Safety Gate) or a stored product code/name."
            ),
            category="INSUFFICIENT_EVIDENCE",
            sources=["Local Reference Store (No Match)"],
        )
        self._log_query(active_actor, response)
        return response

    def _log_query(self, actor: SessionContext, response: AssistantResponse) -> None:
        self._audit.log(
            action_type="AI_ASSISTANT_QUERY",
            outcome=AuditOutcome.SUCCESS,
            actor_user_id=actor.user_id,
            actor_role=actor.role.value,
            entity_type="ai_assistant",
            metadata={
                "category": response.category,
                "source_count": len(response.sources),
                "mode": response.mode,
            },
        )
