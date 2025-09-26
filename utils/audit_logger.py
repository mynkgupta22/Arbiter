"""
Audit Logging System for Fintech Dispute Resolution
Tracks all actions, decisions, and system interactions for compliance
"""

import sqlite3
import pandas as pd
import json
from typing import Dict, List, Any, Optional
from datetime import datetime
from dataclasses import dataclass, asdict
from pathlib import Path
import sys
import os

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import DATABASE_PATH, AUDIT_LOG_CSV


@dataclass
class AuditLogEntry:
    """Data class for audit log entries"""
    timestamp: str
    user_query: str
    action_type: str  # CLASSIFICATION, RESOLUTION, SQL_QUERY, WORKFLOW
    dispute_id: Optional[str] = None
    customer_id: Optional[str] = None
    classification_result: Optional[str] = None
    resolution_suggestion: Optional[str] = None
    sql_query: Optional[str] = None
    sql_result: Optional[str] = None
    confidence: Optional[float] = None
    explanation: Optional[str] = None
    workflow_path: Optional[str] = None
    execution_time: Optional[float] = None
    success: bool = True
    error_message: Optional[str] = None
    session_id: Optional[str] = None
    ip_address: Optional[str] = None


class AuditLogger:
    """Comprehensive audit logging system"""
    
    def __init__(self, db_path: str = None):
        """Initialize audit logger"""
        self.db_path = db_path or str(DATABASE_PATH)
        self.csv_path = AUDIT_LOG_CSV
        self._ensure_audit_table()
    
    def _ensure_audit_table(self):
        """Ensure audit log table exists in database"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME NOT NULL,
                    user_query TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    dispute_id TEXT,
                    customer_id TEXT,
                    classification_result TEXT,
                    resolution_suggestion TEXT,
                    sql_query TEXT,
                    sql_result TEXT,
                    confidence REAL,
                    explanation TEXT,
                    workflow_path TEXT,
                    execution_time REAL,
                    success BOOLEAN NOT NULL DEFAULT 1,
                    error_message TEXT,
                    session_id TEXT,
                    ip_address TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            
            # Create index for better performance
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_audit_timestamp 
                ON audit_log(timestamp)
            ''')
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_audit_action_type 
                ON audit_log(action_type)
            ''')
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_audit_dispute_id 
                ON audit_log(dispute_id)
            ''')
            
            conn.commit()
            conn.close()
            
        except Exception as e:
            print(f"Error setting up audit table: {e}")
    
    def log_entry(self, entry: AuditLogEntry) -> bool:
        """Log an audit entry to both database and CSV"""
        try:
            # Log to database
            self._log_to_database(entry)
            
            # Log to CSV
            self._log_to_csv(entry)
            
            return True
            
        except Exception as e:
            print(f"Error logging audit entry: {e}")
            return False
    
    def _log_to_database(self, entry: AuditLogEntry):
        """Log entry to SQLite database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO audit_log (
                timestamp, user_query, action_type, dispute_id, customer_id,
                classification_result, resolution_suggestion, sql_query, sql_result,
                confidence, explanation, workflow_path, execution_time,
                success, error_message, session_id, ip_address
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            entry.timestamp, entry.user_query, entry.action_type,
            entry.dispute_id, entry.customer_id, entry.classification_result,
            entry.resolution_suggestion, entry.sql_query, entry.sql_result,
            entry.confidence, entry.explanation, entry.workflow_path,
            entry.execution_time, entry.success, entry.error_message,
            entry.session_id, entry.ip_address
        ))
        
        conn.commit()
        conn.close()
    
    def _log_to_csv(self, entry: AuditLogEntry):
        """Log entry to CSV file"""
        # Ensure output directory exists
        self.csv_path.parent.mkdir(exist_ok=True)
        
        # Convert entry to DataFrame
        entry_dict = asdict(entry)
        df = pd.DataFrame([entry_dict])
        
        # Append to CSV (create if doesn't exist)
        if self.csv_path.exists():
            df.to_csv(self.csv_path, mode='a', header=False, index=False)
        else:
            df.to_csv(self.csv_path, mode='w', header=True, index=False)
    
    def log_classification(self, user_query: str, classification_result: Dict, 
                          customer_id: str = None, execution_time: float = None,
                          session_id: str = None) -> bool:
        """Log a classification action"""
        entry = AuditLogEntry(
            timestamp=datetime.now().isoformat(),
            user_query=user_query,
            action_type="CLASSIFICATION",
            dispute_id=classification_result.get("dispute_id"),
            customer_id=customer_id,
            classification_result=json.dumps(classification_result),
            confidence=classification_result.get("confidence"),
            explanation=classification_result.get("explanation"),
            execution_time=execution_time,
            session_id=session_id
        )
        
        return self.log_entry(entry)
    
    def log_resolution(self, user_query: str, resolution_result: Dict,
                      dispute_id: str = None, execution_time: float = None,
                      session_id: str = None) -> bool:
        """Log a resolution suggestion action"""
        entry = AuditLogEntry(
            timestamp=datetime.now().isoformat(),
            user_query=user_query,
            action_type="RESOLUTION",
            dispute_id=dispute_id,
            resolution_suggestion=json.dumps(resolution_result),
            confidence=resolution_result.get("confidence"),
            explanation=resolution_result.get("justification"),
            execution_time=execution_time,
            session_id=session_id
        )
        
        return self.log_entry(entry)
    
    def log_sql_query(self, user_query: str, sql_query: str, sql_result: Dict,
                     execution_time: float = None, session_id: str = None) -> bool:
        """Log a SQL query action"""
        entry = AuditLogEntry(
            timestamp=datetime.now().isoformat(),
            user_query=user_query,
            action_type="SQL_QUERY",
            sql_query=sql_query,
            sql_result=json.dumps(sql_result) if sql_result else None,
            success=sql_result.get("success", False) if sql_result else False,
            error_message=sql_result.get("error") if sql_result else None,
            execution_time=execution_time,
            session_id=session_id
        )
        
        return self.log_entry(entry)
    
    def log_workflow(self, user_query: str, workflow_result: Dict,
                    session_id: str = None) -> bool:
        """Log a complete workflow execution"""
        entry = AuditLogEntry(
            timestamp=datetime.now().isoformat(),
            user_query=user_query,
            action_type="WORKFLOW",
            workflow_path=",".join(workflow_result.get("workflow_path", [])),
            success=workflow_result.get("success", False),
            error_message=workflow_result.get("error"),
            session_id=session_id
        )
        
        return self.log_entry(entry)
    
    def log_activity(self, user_query: str, action_type: str = "ACTIVITY",
                    dispute_id: str = None, customer_id: str = None,
                    classification_result: str = None, resolution_suggestion: str = None,
                    confidence: float = None, explanation: str = None,
                    session_id: str = None, **kwargs) -> bool:
        """Generic activity logger for backward compatibility"""
        entry = AuditLogEntry(
            timestamp=datetime.now().isoformat(),
            user_query=user_query,
            action_type=action_type,
            dispute_id=dispute_id,
            customer_id=customer_id,
            classification_result=classification_result,
            resolution_suggestion=resolution_suggestion,
            confidence=confidence,
            explanation=explanation,
            session_id=session_id
        )
        
        return self.log_entry(entry)
    
    def log_error(self, user_query: str, error_message: str, action_type: str = "ERROR",
                 session_id: str = None) -> bool:
        """Log an error"""
        entry = AuditLogEntry(
            timestamp=datetime.now().isoformat(),
            user_query=user_query,
            action_type=action_type,
            success=False,
            error_message=error_message,
            session_id=session_id
        )
        
        return self.log_entry(entry)
    
    def get_audit_logs(self, limit: int = 100, action_type: str = None,
                      start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """Retrieve audit logs with filtering"""
        try:
            conn = sqlite3.connect(self.db_path)
            
            # Build query
            query = "SELECT * FROM audit_log WHERE 1=1"
            params = []
            
            if action_type:
                query += " AND action_type = ?"
                params.append(action_type)
            
            if start_date:
                query += " AND timestamp >= ?"
                params.append(start_date)
            
            if end_date:
                query += " AND timestamp <= ?"
                params.append(end_date)
            
            query += " ORDER BY timestamp DESC LIMIT ?"
            params.append(limit)
            
            df = pd.read_sql_query(query, conn, params=params)
            conn.close()
            
            return df
            
        except Exception as e:
            print(f"Error retrieving audit logs: {e}")
            return pd.DataFrame()
    
    def get_audit_statistics(self) -> Dict[str, Any]:
        """Get audit log statistics"""
        try:
            conn = sqlite3.connect(self.db_path)
            
            # Total logs
            total_logs = pd.read_sql_query(
                "SELECT COUNT(*) as count FROM audit_log", conn
            ).iloc[0]['count']
            
            # Logs by action type
            action_stats = pd.read_sql_query(
                "SELECT action_type, COUNT(*) as count FROM audit_log GROUP BY action_type", 
                conn
            )
            
            # Success rate
            success_stats = pd.read_sql_query(
                "SELECT success, COUNT(*) as count FROM audit_log GROUP BY success", 
                conn
            )
            
            # Recent activity (last 24 hours)
            recent_activity = pd.read_sql_query(
                "SELECT COUNT(*) as count FROM audit_log WHERE timestamp >= datetime('now', '-1 day')",
                conn
            ).iloc[0]['count']
            
            # Most active customers
            active_customers = pd.read_sql_query(
                """SELECT customer_id, COUNT(*) as activity_count 
                   FROM audit_log 
                   WHERE customer_id IS NOT NULL 
                   GROUP BY customer_id 
                   ORDER BY activity_count DESC 
                   LIMIT 5""",
                conn
            )
            
            conn.close()
            
            return {
                "total_logs": total_logs,
                "action_type_distribution": action_stats.to_dict('records'),
                "success_rate": success_stats.to_dict('records'),
                "recent_activity_24h": recent_activity,
                "most_active_customers": active_customers.to_dict('records')
            }
            
        except Exception as e:
            print(f"Error getting audit statistics: {e}")
            return {}
    
    def export_audit_logs(self, filename: str = None, format: str = "csv") -> str:
        """Export audit logs to file"""
        try:
            if not filename:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"audit_export_{timestamp}.{format}"
            
            # Get all logs
            logs_df = self.get_audit_logs(limit=10000)  # Large limit for export
            
            if format.lower() == "csv":
                logs_df.to_csv(filename, index=False)
            elif format.lower() == "json":
                logs_df.to_json(filename, orient='records', indent=2)
            else:
                raise ValueError(f"Unsupported format: {format}")
            
            return filename
            
        except Exception as e:
            print(f"Error exporting audit logs: {e}")
            return ""
    
    def cleanup_old_logs(self, days_to_keep: int = 90) -> int:
        """Remove audit logs older than specified days"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute(
                "DELETE FROM audit_log WHERE timestamp < datetime('now', '-{} days')".format(days_to_keep)
            )
            
            deleted_count = cursor.rowcount
            conn.commit()
            conn.close()
            
            print(f"Cleaned up {deleted_count} old audit log entries")
            return deleted_count
            
        except Exception as e:
            print(f"Error cleaning up audit logs: {e}")
            return 0


# Integration with workflow
class AuditedWorkflow:
    """Wrapper that adds audit logging to workflow"""
    
    def __init__(self, workflow, audit_logger: AuditLogger = None):
        """Initialize audited workflow"""
        self.workflow = workflow
        self.audit_logger = audit_logger or AuditLogger()
    
    def process_user_input(self, user_input: str, customer_id: str = None,
                          amount: float = None, session_id: str = None) -> Dict[str, Any]:
        """Process user input with full audit logging"""
        start_time = datetime.now()
        
        try:
            # Execute workflow
            result = self.workflow.process_user_input(user_input, customer_id, amount)
            
            execution_time = (datetime.now() - start_time).total_seconds()
            
            # Log classification if performed
            if result.get("classification"):
                self.audit_logger.log_classification(
                    user_query=user_input,
                    classification_result=result["classification"],
                    customer_id=customer_id,
                    execution_time=execution_time,
                    session_id=session_id
                )
            
            # Log resolution if performed
            if result.get("resolution"):
                self.audit_logger.log_resolution(
                    user_query=user_input,
                    resolution_result=result["resolution"],
                    dispute_id=result["classification"].get("dispute_id") if result.get("classification") else None,
                    execution_time=execution_time,
                    session_id=session_id
                )
            
            # Log SQL query if performed
            if result.get("sql_result"):
                self.audit_logger.log_sql_query(
                    user_query=user_input,
                    sql_query=result["sql_result"].get("query", ""),
                    sql_result=result["sql_result"],
                    execution_time=execution_time,
                    session_id=session_id
                )
            
            # Log complete workflow
            self.audit_logger.log_workflow(
                user_query=user_input,
                workflow_result=result,
                session_id=session_id
            )
            
            return result
            
        except Exception as e:
            # Log error
            self.audit_logger.log_error(
                user_query=user_input,
                error_message=str(e),
                session_id=session_id
            )
            
            return {
                "success": False,
                "error": str(e),
                "response": f"System error: {str(e)}"
            }


# Testing function
def test_audit_system():
    """Test the audit logging system"""
    print("📋 Testing Audit Logging System")
    print("=" * 50)
    
    # Initialize audit logger
    audit_logger = AuditLogger()
    
    # Test logging different types of actions
    test_classification = {
        "dispute_id": "TEST_001",
        "predicted_category": "DUPLICATE_CHARGE",
        "confidence": 0.85,
        "explanation": "Test classification"
    }
    
    test_resolution = {
        "dispute_id": "TEST_001",
        "suggested_action": "AUTO_REFUND",
        "justification": "Test resolution",
        "confidence": 0.9
    }
    
    test_sql_result = {
        "success": True,
        "query": "Test query",
        "data": [{"count": 5}]
    }
    
    # Log test entries
    print("1. Logging classification...")
    audit_logger.log_classification("Test classification query", test_classification)
    
    print("2. Logging resolution...")
    audit_logger.log_resolution("Test resolution query", test_resolution, "TEST_001")
    
    print("3. Logging SQL query...")
    audit_logger.log_sql_query("Test SQL query", "SELECT COUNT(*) FROM disputes", test_sql_result)
    
    print("4. Logging error...")
    audit_logger.log_error("Test error query", "Test error message")
    
    # Get statistics
    print("\n📊 Audit Statistics:")
    stats = audit_logger.get_audit_statistics()
    for key, value in stats.items():
        print(f"  {key}: {value}")
    
    # Get recent logs
    print("\n📋 Recent Audit Logs:")
    recent_logs = audit_logger.get_audit_logs(limit=5)
    print(recent_logs[['timestamp', 'action_type', 'user_query', 'success']].to_string(index=False))
    
    print("\n✅ Audit system testing completed!")


if __name__ == "__main__":
    test_audit_system()