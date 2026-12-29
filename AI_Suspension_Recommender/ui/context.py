"""Cached application service container shared across all Streamlit pages."""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st

from config.settings import Settings, get_settings
from database.database_manager import DatabaseManager
from modules.ai_assistant import PharmaceuticalAssistant
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService
from modules.clinical_workflow import ClinicalWorkflow
from modules.contraindication_checker import ContraindicationChecker
from modules.dashboard_service import DashboardService
from modules.explanation_engine import ExplanationEngine
from modules.interaction_checker import InteractionChecker
from modules.patient_manager import PatientManager
from modules.pharmaceutical_manager import PharmaceuticalManager
from modules.recommendation_engine import RecommendationEngine
from modules.report_generator import ReportGenerator
from modules.safety_checker import SafetyChecker
from utils.logging_config import configure_logging
from utils.security import FieldEncryptor


@dataclass
class AppContainer:
    """Single dependency container wired once per Streamlit server process."""

    settings: Settings
    db: DatabaseManager
    encryptor: FieldEncryptor
    audit: AuditLogger
    auth: AuthenticationService
    patients: PatientManager
    products: PharmaceuticalManager
    safety: SafetyChecker
    interactions: InteractionChecker
    contraindications: ContraindicationChecker
    explainer: ExplanationEngine
    engine: RecommendationEngine
    workflow: ClinicalWorkflow
    dashboard: DashboardService
    reports: ReportGenerator
    assistant: PharmaceuticalAssistant


@st.cache_resource
def get_app_container() -> AppContainer:
    """Initialize settings, database schema, security, and all domain services."""
    settings = get_settings()
    settings.validate_for_startup()
    configure_logging(level=settings.log_level)

    db = DatabaseManager(settings.database_url)
    db.init_database()

    encryptor = FieldEncryptor(
        key=settings.encryption_key,
        is_production=settings.is_production,
    )
    audit = AuditLogger(db)
    auth = AuthenticationService(db, settings, audit, encryptor)
    patients = PatientManager(db, auth, audit, encryptor)
    products = PharmaceuticalManager(db, auth, audit)
    safety = SafetyChecker(db, auth, audit, settings.allergen_synonyms_path)
    interactions = InteractionChecker(db, auth, audit)
    contraindications = ContraindicationChecker()
    explainer = ExplanationEngine()
    engine = RecommendationEngine(
        settings=settings,
        safety_checker=safety,
        contraindication_checker=contraindications,
        interaction_checker=interactions,
        explanation_engine=explainer,
    )
    workflow = ClinicalWorkflow(db, auth, audit, engine, safety, interactions)
    dashboard = DashboardService(db)
    reports = ReportGenerator(db, auth, audit, encryptor)
    assistant = PharmaceuticalAssistant(db, auth, audit)

    return AppContainer(
        settings=settings,
        db=db,
        encryptor=encryptor,
        audit=audit,
        auth=auth,
        patients=patients,
        products=products,
        safety=safety,
        interactions=interactions,
        contraindications=contraindications,
        explainer=explainer,
        engine=engine,
        workflow=workflow,
        dashboard=dashboard,
        reports=reports,
        assistant=assistant,
    )
