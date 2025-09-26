"""
Configuration settings for Fintech Dispute Resolution System
"""

import os
from pathlib import Path

# Project paths
PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
CONFIG_DIR = PROJECT_ROOT / "config"

# Database configuration
DATABASE_PATH = DATA_DIR / "disputes.db"
DISPUTES_CSV = DATA_DIR / "disputes.csv"
TRANSACTIONS_CSV = DATA_DIR / "transactions.csv"

# Output files
CLASSIFIED_DISPUTES_CSV = OUTPUTS_DIR / "classified_disputes.csv"
RESOLUTIONS_CSV = OUTPUTS_DIR / "resolutions.csv"
AUDIT_LOG_CSV = OUTPUTS_DIR / "audit_log.csv"

# Classification categories
DISPUTE_CATEGORIES = {
    "DUPLICATE_CHARGE": {
        "keywords": ["charged twice", "duplicate", "two times", "debited twice", "double charge", "charged again"],
        "confidence_threshold": 0.7
    },
    "FAILED_TRANSACTION": {
        "keywords": ["failed but debited", "failed but money", "transaction failed", "payment failed", "failed but deducted"],
        "confidence_threshold": 0.8
    },
    "FRAUD": {
        "keywords": ["fraud", "unauthorized", "did not make", "not authorized", "suspicious", "didn't authorize", "not me"],
        "confidence_threshold": 0.9
    },
    "REFUND_PENDING": {
        "keywords": ["refund pending", "waiting for refund", "refund not received", "refund delay", "pending refund"],
        "confidence_threshold": 0.8
    },
    "OTHERS": {
        "keywords": [],
        "confidence_threshold": 0.5
    }
}

# Resolution actions
RESOLUTION_ACTIONS = {
    "AUTO_REFUND": "Automatic refund processed",
    "MANUAL_REVIEW": "Requires manual review by support team",
    "ESCALATE_TO_BANK": "Escalate to bank for investigation",
    "MARK_FRAUD": "Mark as potential fraud and escalate",
    "ASK_MORE_INFO": "Request additional information from customer"
}

# Fuzzy matching configuration
FUZZY_MATCH_THRESHOLD = 85  # Minimum similarity score for duplicate detection
DUPLICATE_TIME_WINDOW_MINUTES = 30  # Time window to check for duplicates

# LangChain/LangGraph configuration
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
LANGSMITH_API_KEY = os.getenv("LANGSMITH_API_KEY", "")
LANGCHAIN_TRACING_V2 = os.getenv("LANGCHAIN_TRACING_V2", "true")

# SQL Agent configuration
SQL_AGENT_TEMPERATURE = 0.1
MAX_ITERATIONS = 5

# Streamlit configuration
STREAMLIT_PAGE_TITLE = "ARBITER: Fintech Dispute Resolution Assistant"
STREAMLIT_PAGE_ICON = "🏦"
STREAMLIT_LAYOUT = "wide"

# Logging configuration
LOG_LEVEL = "INFO"
LOG_FORMAT = "{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}"