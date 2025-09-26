"""
CSV Data Ingestion and Auto-Processing Pipeline
Handles uploaded CSV files and triggers classification + resolution
"""

import pandas as pd
import sqlite3
from datetime import datetime
import uuid
from typing import Dict, List, Tuple
import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.dispute_classifier import DisputeClassifier
from models.resolution_engine import ResolutionEngine
from utils.audit_logger import AuditLogger
from config.settings import DATABASE_PATH


class CSVDataProcessor:
    """Handles CSV upload, ingestion, and automatic processing"""
    
    def __init__(self, db_path: str = None):
        self.db_path = db_path or str(DATABASE_PATH)
        self.classifier = DisputeClassifier(db_path)
        self.resolution_engine = ResolutionEngine(db_path)
        self.audit_logger = AuditLogger(db_path)
    
    def _validate_dispute_csv(self, df: pd.DataFrame) -> Tuple[bool, str]:
        """Validate dispute CSV structure"""
        required_columns = ['dispute_id', 'customer_id', 'txn_id', 'description', 'amount']
        missing_columns = [col for col in required_columns if col not in df.columns]
        
        if missing_columns:
            return False, f"Missing required columns: {missing_columns}"
        
        # Check for empty critical fields
        for col in ['dispute_id', 'description']:
            if df[col].isnull().any():
                return False, f"Column '{col}' contains null values"
        
        return True, "Valid"
    
    def _validate_transaction_csv(self, df: pd.DataFrame) -> Tuple[bool, str]:
        """Validate transaction CSV structure"""
        required_columns = ['txn_id', 'customer_id', 'amount', 'timestamp', 'status']
        missing_columns = [col for col in required_columns if col not in df.columns]
        
        if missing_columns:
            return False, f"Missing required columns: {missing_columns}"
        
        return True, "Valid"
    
    def _clean_and_standardize_data(self, df: pd.DataFrame, data_type: str) -> pd.DataFrame:
        """Clean and standardize the uploaded data"""
        df_clean = df.copy()
        
        # Add missing columns with defaults
        if data_type == "disputes":
            default_columns = {
                'created_at': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                'txn_type': 'UNKNOWN',
                'channel': 'UNKNOWN'
            }
        else:  # transactions
            default_columns = {
                'channel': 'UNKNOWN',
                'merchant': 'UNKNOWN'
            }
        
        for col, default_val in default_columns.items():
            if col not in df_clean.columns:
                df_clean[col] = default_val
        
        # Clean text fields
        if data_type == "disputes" and 'description' in df_clean.columns:
            df_clean['description'] = df_clean['description'].astype(str).str.strip()
        
        # Ensure amount is numeric
        if 'amount' in df_clean.columns:
            df_clean['amount'] = pd.to_numeric(df_clean['amount'], errors='coerce').fillna(0)
        
        return df_clean
    
    def ingest_disputes_csv(self, csv_file_path: str) -> Dict[str, any]:
        """Ingest dispute CSV and trigger processing"""
        try:
            # Load CSV
            df = pd.read_csv(csv_file_path)
            
            # Validate structure
            is_valid, message = self._validate_dispute_csv(df)
            if not is_valid:
                return {"success": False, "error": f"CSV validation failed: {message}"}
            
            # Clean and standardize
            df_clean = self._clean_and_standardize_data(df, "disputes")
            
            # Insert into database
            conn = sqlite3.connect(self.db_path)
            
            # Check if disputes table exists, create if not
            self._ensure_disputes_table(conn)
            
            # Insert data (replace existing disputes with same IDs to avoid duplicates)
            # First, remove any existing disputes with the same IDs
            cursor = conn.cursor()
            dispute_ids_to_remove = list(df_clean['dispute_id'])
            if dispute_ids_to_remove:
                placeholders = ','.join(['?' for _ in dispute_ids_to_remove])
                cursor.execute(f"DELETE FROM disputes WHERE dispute_id IN ({placeholders})", dispute_ids_to_remove)
                conn.commit()
            
            # Then insert the new data
            df_clean.to_sql('disputes', conn, if_exists='append', index=False)
            
            conn.close()
            
            # Auto-process the uploaded disputes
            processing_results = self._auto_process_uploaded_disputes(list(df_clean['dispute_id']))
            
            return {
                "success": True,
                "disputes_loaded": len(df_clean),
                "processing_results": processing_results,
                "message": f"Successfully loaded and processed {len(df_clean)} disputes"
            }
            
        except Exception as e:
            return {"success": False, "error": f"Error processing disputes CSV: {str(e)}"}
    
    def ingest_transactions_csv(self, csv_file_path: str) -> Dict[str, any]:
        """Ingest transaction CSV"""
        try:
            # Load CSV
            df = pd.read_csv(csv_file_path)
            
            # Validate structure
            is_valid, message = self._validate_transaction_csv(df)
            if not is_valid:
                return {"success": False, "error": f"CSV validation failed: {message}"}
            
            # Clean and standardize
            df_clean = self._clean_and_standardize_data(df, "transactions")
            
            # Insert into database
            conn = sqlite3.connect(self.db_path)
            
            # Check if transactions table exists, create if not
            self._ensure_transactions_table(conn)
            
            # Insert data (replace existing transactions with same IDs to avoid duplicates)
            # First, remove any existing transactions with the same IDs
            cursor = conn.cursor()
            txn_ids_to_remove = list(df_clean['txn_id'])
            if txn_ids_to_remove:
                placeholders = ','.join(['?' for _ in txn_ids_to_remove])
                cursor.execute(f"DELETE FROM transactions WHERE txn_id IN ({placeholders})", txn_ids_to_remove)
                conn.commit()
            
            # Then insert the new data
            df_clean.to_sql('transactions', conn, if_exists='append', index=False)
            
            conn.close()
            
            return {
                "success": True,
                "transactions_loaded": len(df_clean),
                "message": f"Successfully loaded {len(df_clean)} transactions"
            }
            
        except Exception as e:
            return {"success": False, "error": f"Error processing transactions CSV: {str(e)}"}
    
    def _auto_process_uploaded_disputes(self, dispute_ids: List[str]) -> Dict[str, any]:
        """Automatically classify and resolve uploaded disputes"""
        results = {
            "classified": 0,
            "resolved": 0,
            "errors": [],
            "classifications": [],
            "resolutions": []
        }
        
        try:
            # 1. Classify the uploaded disputes
            classification_results = self.classifier.classify_disputes(dispute_ids)
            results["classified"] = len(classification_results)
            results["classifications"] = [
                {
                    "dispute_id": r.dispute_id,
                    "category": r.predicted_category,
                    "confidence": r.confidence
                } for r in classification_results
            ]
            
            # 2. Generate resolutions for classified disputes
            resolutions_to_save = []  # Collect resolutions for database saving
            for classification in classification_results:
                try:
                    resolution = self.resolution_engine.suggest_resolution(classification)
                    results["resolutions"].append({
                        "dispute_id": resolution.dispute_id,
                        "action": resolution.suggested_action,
                        "priority": resolution.priority
                    })
                    resolutions_to_save.append(resolution)  # Add to list for saving
                    results["resolved"] += 1
                    
                    # 3. Log to audit trail
                    self.audit_logger.log_activity(
                        user_query=f"Auto-processed uploaded dispute: {classification.dispute_id}",
                        action_type="AUTO_CLASSIFICATION",
                        dispute_id=classification.dispute_id,
                        classification_result=classification.predicted_category,
                        resolution_suggestion=resolution.suggested_action,
                        confidence=classification.confidence,
                        explanation=f"Uploaded CSV auto-processing: {classification.explanation}"
                    )
                    
                except Exception as e:
                    results["errors"].append(f"Resolution failed for {classification.dispute_id}: {str(e)}")
            
            # 4. Save resolutions to dispute_resolutions table
            if resolutions_to_save:
                self.resolution_engine.save_resolutions_to_db(resolutions_to_save)
            
            # 5. Update database with classifications
            self._update_dispute_classifications(classification_results)
            
            # 6. Auto-export CSV files for demo
            try:
                from datetime import datetime
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                
                # Export classifications
                class_export = self.classifier.export_classified_disputes(f"uploaded_classifications_{timestamp}.csv")
                print(f"📊 Auto-exported classifications: {class_export}")
                
                # Export resolutions  
                res_export = self.resolution_engine.export_resolutions(f"uploaded_resolutions_{timestamp}.csv")
                print(f"🔧 Auto-exported resolutions: {res_export}")
                
                results["auto_exports"] = {
                    "classifications": class_export,
                    "resolutions": res_export
                }
                
            except Exception as e:
                print(f"⚠️ Auto-export failed: {e}")
                results["auto_exports"] = {"error": str(e)}
            
            return results
            
        except Exception as e:
            results["errors"].append(f"Auto-processing failed: {str(e)}")
            return results
    
    def _update_dispute_classifications(self, classifications):
        """Update dispute records with classification results"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            for classification in classifications:
                cursor.execute("""
                    UPDATE disputes 
                    SET category = ?, 
                        resolution = ?
                    WHERE dispute_id = ?
                """, (
                    classification.predicted_category,
                    classification.explanation,
                    classification.dispute_id
                ))
            
            conn.commit()
            conn.close()
            
        except Exception as e:
            print(f"Error updating classifications: {e}")
    
    def _ensure_disputes_table(self, conn):
        """Ensure disputes table exists with correct schema"""
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS disputes (
                dispute_id TEXT PRIMARY KEY,
                customer_id TEXT,
                txn_id TEXT,
                description TEXT,
                txn_type TEXT,
                channel TEXT,
                amount REAL,
                created_at DATETIME,
                category TEXT,
                resolution TEXT
            )
        """)
        conn.commit()
    
    def _ensure_transactions_table(self, conn):
        """Ensure transactions table exists with correct schema"""
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                txn_id TEXT PRIMARY KEY,
                customer_id TEXT,
                amount REAL,
                status TEXT,
                timestamp DATETIME,
                channel TEXT,
                merchant TEXT,
                created_at DATETIME
            )
        """)
        conn.commit()
    
    def process_csv_batch(self, disputes_csv: str = None, transactions_csv: str = None) -> Dict[str, any]:
        """Process both disputes and transactions CSVs in sequence"""
        results = {
            "disputes": None,
            "transactions": None,
            "summary": {}
        }
        
        # Process transactions first (needed for cross-references)
        if transactions_csv:
            results["transactions"] = self.ingest_transactions_csv(transactions_csv)
        
        # Then process disputes (will trigger classification and resolution)
        if disputes_csv:
            results["disputes"] = self.ingest_disputes_csv(disputes_csv)
        
        # Generate summary
        total_disputes = results["disputes"]["disputes_loaded"] if results["disputes"] and results["disputes"]["success"] else 0
        total_transactions = results["transactions"]["transactions_loaded"] if results["transactions"] and results["transactions"]["success"] else 0
        
        results["summary"] = {
            "total_disputes_processed": total_disputes,
            "total_transactions_loaded": total_transactions,
            "auto_classification_completed": bool(results["disputes"] and results["disputes"]["success"]),
            "audit_trail_updated": True
        }
        
        return results


# Integration function for easy use
def process_uploaded_csvs(disputes_csv_path: str, transactions_csv_path: str = None):
    """
    Main function to process uploaded CSV files
    This is what should be called when CSVs are uploaded
    """
    processor = CSVDataProcessor()
    
    print("Starting CSV processing pipeline...")
    
    # Process the files
    results = processor.process_csv_batch(
        disputes_csv=disputes_csv_path,
        transactions_csv=transactions_csv_path
    )
    
    # Print results
    if results["disputes"] and results["disputes"]["success"]:
        processing_results = results["disputes"]["processing_results"]
        print(f"✅ Processed {results['summary']['total_disputes_processed']} disputes")
        print(f"   - Classified: {processing_results['classified']}")
        print(f"   - Resolutions generated: {processing_results['resolved']}")
        print(f"   - Audit entries created: {processing_results['classified']}")
        
        if processing_results['errors']:
            print(f"   - Errors: {len(processing_results['errors'])}")
            for error in processing_results['errors']:
                print(f"     • {error}")
    
    if results["transactions"] and results["transactions"]["success"]:
        print(f"✅ Loaded {results['summary']['total_transactions_loaded']} transactions")
    
    return results



if __name__ == "__main__":
    # Example usage
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python csv_processor.py <disputes.csv> [transactions.csv]")
        sys.exit(1)
    
    disputes_file = sys.argv[1]
    transactions_file = sys.argv[2] if len(sys.argv) > 2 else None
    
    process_uploaded_csvs(disputes_file, transactions_file)