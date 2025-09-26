"""
Streamlit Dashboard for Fintech Dispute Resolution Assistant
"""

import streamlit as st
import pandas as pd
import plotly.express as px
import sqlite3
import uuid
import sys
import os
import tempfile
from pathlib import Path

# Add project root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.workflow import DisputeAssistantWorkflow
from models.dispute_classifier import DisputeClassifier
from models.resolution_engine import ResolutionEngine
from models.fuzzy_duplicate_detector import FuzzyDuplicateDetector
from utils.audit_logger import AuditLogger, AuditedWorkflow
from config.settings import STREAMLIT_PAGE_TITLE, STREAMLIT_PAGE_ICON, STREAMLIT_LAYOUT, DATABASE_PATH
from models.csv_handler import CSVDataProcessor, process_uploaded_csvs

# --- Page Config and CSS ---
st.set_page_config(
    page_title=STREAMLIT_PAGE_TITLE,
    page_icon=STREAMLIT_PAGE_ICON,
    layout=STREAMLIT_LAYOUT,
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    .main-header { font-size: 2.5rem; color: #1f77b4; text-align: center; margin-bottom: 2rem; }
    .metric-card { background-color: #f0f2f6; padding: 1rem; border-radius: 0.5rem; border-left: 4px solid #1f77b4; }
    .stButton>button { width: 100%; }
</style>
""", unsafe_allow_html=True)


# --- Data Handling and Initialization ---

def create_db_from_csvs(disputes_file, transactions_file, session_id):
    """Creates a temporary SQLite database from uploaded CSV files."""
    try:
        disputes_df = pd.read_csv(disputes_file)
        transactions_df = pd.read_csv(transactions_file)
        temp_db_path = Path(f"/tmp/temp_db_{session_id}.sqlite")
        conn = sqlite3.connect(temp_db_path)
        
        disputes_df.to_sql('disputes', conn, if_exists='replace', index=False)
        transactions_df.to_sql('transactions', conn, if_exists='replace', index=False)
        
        # CRITICAL FIX: Create the audit_log table in the temp DB so the workflow doesn't fail
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp DATETIME NOT NULL, session_id TEXT,
                action_type TEXT NOT NULL, user_query TEXT, dispute_id TEXT, success BOOLEAN,
                confidence REAL, explanation TEXT, error_message TEXT, execution_time REAL
            );
        """)
        conn.close()
        return str(temp_db_path)
    except Exception as e:
        st.error(f"Error creating database from CSVs: {e}")
        return None

@st.cache_resource
def initialize_models(db_path: str, session_id: str):
    """Initialize and cache all models for a given database path."""
    st.info(f"Initializing models for data source: {db_path}")
    try:
        main_audit_logger = AuditLogger()
        temp_audit_logger = AuditLogger(db_path=db_path) if "temp_db" in db_path else main_audit_logger
        
        workflow = DisputeAssistantWorkflow()
        audited_workflow = AuditedWorkflow(workflow, temp_audit_logger)
        
        return {
            "classifier": DisputeClassifier(db_path=db_path),
            "resolution_engine": ResolutionEngine(db_path=db_path),
            "detector": FuzzyDuplicateDetector(db_path=db_path),
            "audited_workflow": audited_workflow,
            "main_audit_logger": main_audit_logger
        }
    except Exception as e:
        st.error(f"Error initializing models: {e}")
        return None

@st.cache_data
def load_data(db_path: str, session_id: str):
    """Load and cache data from the specified database path."""
    try:
        classifier = DisputeClassifier(db_path=db_path)
        detector = FuzzyDuplicateDetector(db_path=db_path)
        main_audit_logger = AuditLogger()

        return {
            "classification_stats": classifier.get_classification_stats(),
            "duplicate_stats": detector.get_duplicate_statistics(),
            "audit_stats": main_audit_logger.get_audit_statistics(),
            "recent_logs": main_audit_logger.get_audit_logs(limit=50)
        }
    except Exception as e:
        st.error(f"Error loading data from '{db_path}': {e}")
        return None


# --- UI Components ---

def create_metrics_dashboard(data):
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Disputes", data["classification_stats"].get("total_disputes", 0))
    col2.metric("Duplicate Pairs Found", data["duplicate_stats"].get("total_duplicates", 0))
    col3.metric("Avg Classification Confidence", f"{data['classification_stats'].get('average_confidence', 0):.2f}")
    col4.metric("Activity (24h)", data["audit_stats"].get("recent_activity_24h", 0))

def create_classification_charts(classification_stats):
    if not classification_stats.get("category_distribution"):
        st.warning("No classification data available to display charts.")
        return
    
    col1, col2 = st.columns(2)
    with col1:
        fig_pie = px.pie(
            values=list(classification_stats["category_distribution"].values()),
            names=list(classification_stats["category_distribution"].keys()),
            title="Dispute Category Distribution"
        )
        st.plotly_chart(fig_pie, use_container_width=True)
    with col2:
        high_conf = classification_stats.get("high_confidence_count", 0)
        low_conf = classification_stats.get("low_confidence_count", 0)
        total = classification_stats.get("total_disputes", 1)
        confidence_data = pd.DataFrame({
            "Confidence Level": ["High (≥0.8)", "Medium", "Low (<0.5)"],
            "Count": [high_conf, total - high_conf - low_conf, low_conf]
        })
        fig_bar = px.bar(confidence_data, x="Confidence Level", y="Count", title="Confidence Distribution")
        st.plotly_chart(fig_bar, use_container_width=True)

def create_duplicate_analysis(duplicate_stats):
    if duplicate_stats.get("total_duplicates", 0) == 0:
        st.warning("No duplicate transactions detected in the current data source.")
        return
    
    col1, col2 = st.columns(2)
    with col1:
        match_types = duplicate_stats.get("match_type_distribution", {})
        if match_types:
            fig_match = px.bar(x=list(match_types.keys()), y=list(match_types.values()), title="Duplicate Match Types")
            st.plotly_chart(fig_match, use_container_width=True)
    with col2:
        st.metric("Average Detection Confidence", f"{duplicate_stats.get('average_confidence', 0):.2f}")
        st.metric("Average Time Difference", f"{duplicate_stats.get('average_time_difference_minutes', 0):.1f} min")
        st.metric("Average Amount Difference", f"${duplicate_stats.get('average_amount_difference', 0):.2f}")

def create_audit_trail(audit_logs):
    if audit_logs.empty:
        st.warning("No audit logs available.")
        return
    
    for _, log in audit_logs.head(20).iterrows():
        with st.expander(f"{log['timestamp']} - {log['action_type']} ({'✅ Success' if log['success'] else '❌ Failed'})"):
            st.json(log.to_dict())

def chat_interface(models):
    st.markdown("### 🤖 AI Dispute Assistant")
    
    # Conversation controls in sidebar
    with st.sidebar:
        st.markdown("### 💬 Conversation")
        
        # Show conversation history count
        if hasattr(models["audited_workflow"].workflow, 'conversation_memory'):
            history = models["audited_workflow"].workflow.get_conversation_history(st.session_state.session_id)
            st.info(f"Messages: {len(history)}")
            
            # Clear conversation button
            if st.button("🗑️ Clear Chat History", help="Clear conversation memory"):
                models["audited_workflow"].workflow.clear_conversation_history(st.session_state.session_id)
                st.session_state.messages = []
                st.success("Chat history cleared!")
                st.rerun()
        
        # Show recent context (optional debug info)
        if st.checkbox("Show Context", help="Show recent conversation context for debugging"):
            if hasattr(models["audited_workflow"].workflow, 'conversation_memory'):
                context = models["audited_workflow"].workflow.conversation_memory.get_conversation_context(st.session_state.session_id)
                if context:
                    st.text_area("Recent Context", context, height=100, disabled=True)
                else:
                    st.info("No conversation context yet")
    
    # Main chat interface
    if "messages" not in st.session_state:
        st.session_state.messages = []
    
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
    
    if prompt := st.chat_input("Describe a dispute or ask an analytical question..."):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        
        with st.chat_message("assistant"):
            with st.spinner("Processing..."):
                result = models["audited_workflow"].process_user_input(
                    user_input=prompt,
                    session_id=st.session_state.session_id
                )
            response = result.get("response", "An error occurred.")
            st.markdown(response)
            st.session_state.messages.append({"role": "assistant", "content": response})

def csv_upload_interface():
    """CSV Upload and Processing Interface"""
    st.markdown("### 📁 Upload CSV Files for Processing")
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.markdown("**Disputes CSV**")
        disputes_file = st.file_uploader(
            "Upload disputes CSV", 
            type=['csv'], 
            key="disputes_upload",
            help="Required columns: dispute_id, customer_id, txn_id, description, amount"
        )
        
        if disputes_file:
            # Preview
            df_preview = pd.read_csv(disputes_file)
            st.write(f"Preview ({len(df_preview)} rows):")
            st.dataframe(df_preview.head())
    
    with col2:
        st.markdown("**Transactions CSV (Optional)**")
        transactions_file = st.file_uploader(
            "Upload transactions CSV", 
            type=['csv'], 
            key="transactions_upload",
            help="Required columns: txn_id, customer_id, amount, timestamp, status"
        )
        
        if transactions_file:
            # Preview
            df_preview = pd.read_csv(transactions_file)
            st.write(f"Preview ({len(df_preview)} rows):")
            st.dataframe(df_preview.head())
    
    # Process button
    if st.button("🚀 Process CSV Files", type="primary", disabled=not disputes_file):
        if disputes_file:
            with st.spinner("Processing CSV files..."):
                try:
                    # Save uploaded files temporarily
                    with tempfile.NamedTemporaryFile(delete=False, suffix='.csv') as tmp_disputes:
                        tmp_disputes.write(disputes_file.getvalue())
                        disputes_path = tmp_disputes.name
                    
                    transactions_path = None
                    if transactions_file:
                        with tempfile.NamedTemporaryFile(delete=False, suffix='.csv') as tmp_transactions:
                            tmp_transactions.write(transactions_file.getvalue())
                            transactions_path = tmp_transactions.name
                    
                    # Process the files
                    results = process_uploaded_csvs(disputes_path, transactions_path)
                    
                    # Display results
                    if results["disputes"] and results["disputes"]["success"]:
                        st.success("✅ CSV Processing Completed!")
                        
                        processing_results = results["disputes"]["processing_results"]
                        
                        # Show metrics
                        metric_col1, metric_col2, metric_col3, metric_col4 = st.columns(4)
                        with metric_col1:
                            st.metric("Disputes Loaded", results["summary"]["total_disputes_processed"])
                        with metric_col2:
                            st.metric("Classifications", processing_results["classified"])
                        with metric_col3:
                            st.metric("Resolutions", processing_results["resolved"])
                        with metric_col4:
                            st.metric("Audit Entries", processing_results["classified"])
                        
                        # Show classification breakdown
                        if processing_results["classifications"]:
                            st.markdown("### Classification Results")
                            class_df = pd.DataFrame(processing_results["classifications"])
                            
                            # Category distribution chart
                            category_counts = class_df['category'].value_counts()
                            fig_categories = px.pie(
                                values=category_counts.values,
                                names=category_counts.index,
                                title="Uploaded Disputes Classification"
                            )
                            st.plotly_chart(fig_categories, use_container_width=True)
                            
                            # Details table
                            st.dataframe(class_df)
                        
                        # Show resolution breakdown
                        if processing_results["resolutions"]:
                            st.markdown("### Resolution Actions")
                            res_df = pd.DataFrame(processing_results["resolutions"])
                            
                            action_counts = res_df['action'].value_counts()
                            fig_actions = px.bar(
                                x=action_counts.index,
                                y=action_counts.values,
                                title="Resolution Actions Distribution"
                            )
                            st.plotly_chart(fig_actions, use_container_width=True)
                        
                        # Show errors if any
                        if processing_results["errors"]:
                            st.warning("⚠️ Some errors occurred during processing:")
                            for error in processing_results["errors"]:
                                st.error(error)
                        
                        # Export options
                        st.markdown("### 📥 Export Results")
                        col_exp1, col_exp2 = st.columns(2)
                        
                        with col_exp1:
                            if st.button("Export classified_disputes.csv"):
                                classifier = DisputeClassifier()
                                filename = classifier.export_classified_disputes()
                                st.success(f"Exported: {filename}")
                        
                        with col_exp2:
                            if st.button("Export resolutions.csv"):
                                engine = ResolutionEngine()
                                filename = engine.export_resolutions()
                                st.success(f"Exported: {filename}")
                    
                    else:
                        error_msg = results["disputes"]["error"] if results["disputes"] else "Unknown error"
                        st.error(f"❌ Processing failed: {error_msg}")
                    
                    # Clean up temp files
                    try:
                        os.unlink(disputes_path)
                        if transactions_path:
                            os.unlink(transactions_path)
                    except:
                        pass
                
                except Exception as e:
                    st.error(f"❌ Error processing CSV files: {str(e)}")
        
        else:
            st.warning("Please upload a disputes CSV file to proceed.")
# --- Main Application Logic ---

def main():
    st.markdown(f'<h1 class="main-header">{STREAMLIT_PAGE_ICON} {STREAMLIT_PAGE_TITLE}</h1>', unsafe_allow_html=True)
    
    if 'session_id' not in st.session_state:
        st.session_state.session_id = str(uuid.uuid4())

    # --- Data Source Selection and Management ---
    # st.sidebar.title("⚙️ Configuration")
    # data_source = st.sidebar.radio(
    #     "Select Data Source",
    #     ("Default Database", "Upload CSV Files"),
    #     key="data_source_selector",
    #     on_change=lambda: st.session_state.pop('db_path', None)
    # )

    db_path = str(DATABASE_PATH)

    # if data_source == "Upload CSV Files":
    #     if st.session_state.get('db_path') and "temp_db" in st.session_state.db_path:
    #         db_path = st.session_state.db_path
    #         st.sidebar.success("✅ Using uploaded CSV data.")
    #         if st.sidebar.button("Clear Uploaded Data"):
    #             st.session_state.pop('db_path', None)
    #             st.cache_resource.clear()
    #             st.cache_data.clear()
    #             st.rerun()
    #     else:
    #         st.sidebar.info("Upload both files to begin analysis.")
    #         disputes_file = st.sidebar.file_uploader("Upload Disputes CSV", type="csv")
    #         transactions_file = st.sidebar.file_uploader("Upload Transactions CSV", type="csv")

    #         if disputes_file and transactions_file:
    #             with st.spinner("Processing CSV files..."):
    #                 temp_db_path = create_db_from_csvs(disputes_file, transactions_file, st.session_state.session_id)
    #             if temp_db_path:
    #                 st.session_state.db_path = temp_db_path
    #                 st.rerun()
    #         else:
    #             st.info("⬅️ Please upload both `disputes.csv` and `transactions.csv` in the sidebar to proceed.")
    #             return
    # else:
    #     db_path = str(DATABASE_PATH)

    # --- Initialization based on confirmed data source ---
    models = initialize_models(db_path, st.session_state.session_id)
    data = load_data(db_path, st.session_state.session_id)

    if not models or not data:
        st.error("Failed to initialize models or load data. Please check the configuration and data source.")
        return

    st.sidebar.title("Navigation")
    page = st.sidebar.selectbox("Choose a page", ["🏠 Dashboard","📁 CSV Upload", "💬 Chat Assistant", "📊 Analytics", "🔍 Duplicate Detection", "📋 Audit Trail"])
    
    # --- Page Routing ---
    if page == "🏠 Dashboard":
        st.markdown("## Dashboard Overview")
        st.info(f"**Active Data Source:** `{os.path.basename(db_path)}`")
        create_metrics_dashboard(data)
        
        # Quick Export Section
        st.markdown("### 📥 Quick Export")
        col_export1, col_export2 = st.columns(2)
        
        with col_export1:
            if st.button("📊 Export Classifications", help="Export all classification results with timestamp"):
                with st.spinner("Exporting classifications..."):
                    classifier = DisputeClassifier(db_path=db_path)
                    filename = classifier.export_classified_disputes()
                    st.success(f"✅ Exported to: `{filename}`")
        
        with col_export2:
            if st.button("🔧 Export Resolutions", help="Export all resolution suggestions with timestamp"):
                with st.spinner("Exporting resolutions..."):
                    engine = ResolutionEngine(db_path=db_path)
                    filename = engine.export_resolutions()
                    st.success(f"✅ Exported to: `{filename}`")
        
        st.markdown("### System Status")
        st.success("All local engines are online.")
        if os.getenv("OPENAI_API_KEY"):
            st.success("SQL Agent (OpenAI) is online.")
        else:
            st.warning("SQL Agent is offline (OpenAI API key not found).")

    elif page == "💬 Chat Assistant":
        chat_interface(models)
    
    elif page == "📊 Analytics":
        st.markdown("## Analytics Dashboard")
        create_classification_charts(data["classification_stats"])
        
    elif page == "🔍 Duplicate Detection":
        st.markdown("## Duplicate Detection Analysis")
        create_duplicate_analysis(data["duplicate_stats"])
        if st.button("🔄 Refresh Detection Analysis"):
            st.cache_data.clear()
            st.rerun()
    
    elif page == "📋 Audit Trail":
        st.markdown("## Audit Trail")
        st.info("Showing the last 20 entries from the persistent audit log.")
        create_audit_trail(data["recent_logs"])

    elif page == "📁 CSV Upload":
        csv_upload_interface()    

    st.markdown("---")
    st.markdown("**Fintech Dispute Resolution Assistant** | Built with Streamlit, LangChain, and LangGraph")

if __name__ == "__main__":
    main()