"""
Resolution Suggestion Engine for Dispute Management
Provides intelligent suggestions based on classification results and DB cross-checks
"""

import sqlite3
import pandas as pd
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import RESOLUTION_ACTIONS, DATABASE_PATH
from models.dispute_classifier import DisputeClassifier, ClassificationResult


@dataclass
class ResolutionSuggestion:
    """Data class for resolution suggestions"""
    dispute_id: str
    suggested_action: str
    justification: str
    priority: str  # HIGH, MEDIUM, LOW
    estimated_resolution_time: str
    required_approvals: List[str]
    additional_checks: List[str]
    confidence: float


class ResolutionEngine:
    """Intelligent resolution suggestion engine with fallback logic"""
    
    def __init__(self, db_path: str = None):
        """Initialize resolution engine"""
        self.db_path = db_path or str(DATABASE_PATH)
        self.classifier = DisputeClassifier(db_path)
        self.resolution_actions = RESOLUTION_ACTIONS
        
    def _connect_db(self) -> sqlite3.Connection:
        """Create database connection"""
        return sqlite3.connect(self.db_path)
    
    def _check_customer_history(self, customer_id: str) -> Dict[str, any]:
        """Check customer's dispute and transaction history"""
        try:
            conn = self._connect_db()
            
            # Get customer dispute history
            disputes_query = """
                SELECT COUNT(*) as total_disputes,
                       COUNT(CASE WHEN category = 'FRAUD' THEN 1 END) as fraud_disputes
                FROM disputes 
                WHERE customer_id = ?
            """
            
            dispute_history = pd.read_sql(disputes_query, conn, params=[customer_id])
            
            # Get customer transaction volume
            txn_query = """
                SELECT COUNT(*) as total_transactions,
                       SUM(amount) as total_amount,
                       COUNT(CASE WHEN status = 'FAILED' THEN 1 END) as failed_transactions
                FROM transactions 
                WHERE customer_id = ?
            """
            
            txn_history = pd.read_sql(txn_query, conn, params=[customer_id])
            
            conn.close()
            
            return {
                "total_disputes": dispute_history.iloc[0]['total_disputes'],
                "fraud_disputes": dispute_history.iloc[0]['fraud_disputes'],
                "total_transactions": txn_history.iloc[0]['total_transactions'],
                "total_amount": txn_history.iloc[0]['total_amount'] or 0,
                "failed_transactions": txn_history.iloc[0]['failed_transactions']
            }
            
        except Exception as e:
            return {"error": str(e)}
    
    def _check_merchant_history(self, merchant: str) -> Dict[str, any]:
        """Check merchant's dispute and transaction history"""
        try:
            conn = self._connect_db()
            
            # Get disputes related to this merchant
            merchant_disputes_query = """
                SELECT COUNT(*) as merchant_disputes,
                       COUNT(CASE WHEN d.category = 'FRAUD' THEN 1 END) as merchant_fraud_disputes
                FROM disputes d
                JOIN transactions t ON d.txn_id = t.txn_id
                WHERE t.merchant = ?
            """
            
            merchant_data = pd.read_sql(merchant_disputes_query, conn, params=[merchant])
            
            conn.close()
            
            return {
                "merchant_disputes": merchant_data.iloc[0]['merchant_disputes'],
                "merchant_fraud_disputes": merchant_data.iloc[0]['merchant_fraud_disputes']
            }
            
        except Exception as e:
            return {"error": str(e)}
    
    def _suggest_duplicate_charge_resolution(self, classification: ClassificationResult, 
                                           customer_history: Dict) -> ResolutionSuggestion:
        """Suggest resolution for duplicate charge disputes"""
        
        db_check = classification.db_cross_check
        
        # If DB confirms duplicates, auto-refund
        if db_check.get("has_duplicates", False):
            best_match = max(db_check["matches"], key=lambda d: d.similarity_score)
            
            # Rule 1: Very high similarity -> Auto-refund
            if best_match.similarity_score >= 90:
                return ResolutionSuggestion(
                    dispute_id=classification.dispute_id,
                    suggested_action="AUTO_REFUND",
                    justification=f"High-confidence duplicate found with {best_match.similarity_score:.1f}% similarity. Safe to auto-refund.",
                    priority="MEDIUM", estimated_resolution_time="2-4 hours",
                    required_approvals=["SYSTEM_AUTO"], additional_checks=["Verify refund amount"],
                    confidence=0.95
                )
            # Rule 2: Medium similarity -> Manual review
            elif best_match.similarity_score >= 75:
                return ResolutionSuggestion(
                    dispute_id=classification.dispute_id,
                    suggested_action="MANUAL_REVIEW",
                    justification=f"Strong potential duplicate found with {best_match.similarity_score:.1f}% similarity. Requires manual confirmation.",
                    priority="MEDIUM", estimated_resolution_time="1 business day",
                    required_approvals=["LEVEL_1_SUPPORT"], additional_checks=["Review transaction details", "Confirm with customer if needed"],
                    confidence=0.80
                )

        # Fallback: No strong DB evidence, rely on keyword confidence
        if classification.confidence >= 0.7:
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="MANUAL_REVIEW",
                justification="Possible duplicate based on keywords, but no strong matches found in DB. Requires investigation.",
                priority="LOW", estimated_resolution_time="1-2 business days",
                required_approvals=["LEVEL_1_SUPPORT"], additional_checks=["Contact merchant", "Verify customer claim"],
                confidence=0.65
            )
        
        # Default: Low confidence -> Ask for more info
        return ResolutionSuggestion(
            dispute_id=classification.dispute_id,
            suggested_action="ASK_MORE_INFO",
            justification="Unclear duplicate charge claim with no database evidence. Need more information.",
            priority="LOW", estimated_resolution_time="3-5 business days",
            required_approvals=["CUSTOMER_RESPONSE"], additional_checks=["Request transaction receipts"],
            confidence=0.5
        )
    
    def _suggest_failed_transaction_resolution(self, classification: ClassificationResult,
                                             customer_history: Dict) -> ResolutionSuggestion:
        """Suggest resolution for failed transaction disputes"""
        
        db_check = classification.db_cross_check
        
        # If transaction is confirmed failed in DB
        if db_check.get("found", False) and db_check.get("status") in ["FAILED", "CANCELLED"]:
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="ESCALATE_TO_BANK",
                justification=f"Transaction confirmed as {db_check['status']} in database but customer reports debit. Requires bank investigation for reversal.",
                priority="HIGH",
                estimated_resolution_time="3-5 business days",
                required_approvals=["LEVEL_2_SUPPORT", "BANK_PARTNER"],
                additional_checks=["Bank statement verification", "Gateway logs review", "Reconciliation check"],
                confidence=0.9
            )
        
        # If transaction shows SUCCESS but customer claims failure
        elif db_check.get("found", False) and db_check.get("status") == "SUCCESS":
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="MANUAL_REVIEW",
                justification=f"Transaction shows SUCCESS in database but customer reports failure. Possible timing issue or merchant non-delivery.",
                priority="MEDIUM",
                estimated_resolution_time="2-3 business days",
                required_approvals=["LEVEL_1_SUPPORT"],
                additional_checks=["Contact merchant for delivery confirmation", "Check gateway timestamps", "Customer bank statement"],
                confidence=0.6
            )
        
        # Transaction not found in DB
        else:
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="ASK_MORE_INFO",
                justification="Transaction not found in our database. Need more details to investigate.",
                priority="MEDIUM",
                estimated_resolution_time="2-4 business days",
                required_approvals=["CUSTOMER_RESPONSE"],
                additional_checks=["Request transaction ID", "Bank statement copy", "Timeline details"],
                confidence=0.4
            )
    
    def _suggest_fraud_resolution(self, classification: ClassificationResult,
                                customer_history: Dict, merchant_history: Dict) -> ResolutionSuggestion:
        """Suggest resolution for fraud disputes"""
        
        # Fraud always gets high priority
        fraud_history = customer_history.get("fraud_disputes", 0)
        merchant_fraud = merchant_history.get("merchant_fraud_disputes", 0)
        
        # High-risk scenario: multiple fraud reports or merchant with fraud history
        if fraud_history > 1 or merchant_fraud > 2:
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="MARK_FRAUD",
                justification=f"High-risk fraud case. Customer has {fraud_history} previous fraud disputes. Merchant has {merchant_fraud} fraud-related disputes. Immediate escalation required.",
                priority="HIGH",
                estimated_resolution_time="24-48 hours",
                required_approvals=["FRAUD_TEAM", "COMPLIANCE"],
                additional_checks=["Block card/account", "Law enforcement notification", "Enhanced verification"],
                confidence=0.95
            )
        
        # Standard fraud case
        else:
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="MARK_FRAUD",
                justification="Potential fraud reported by customer. Standard fraud investigation protocol required.",
                priority="HIGH",
                estimated_resolution_time="2-3 business days",
                required_approvals=["FRAUD_TEAM"],
                additional_checks=["Transaction verification", "Customer identity check", "Merchant investigation"],
                confidence=0.85
            )
    
    def _suggest_refund_pending_resolution(self, classification: ClassificationResult,
                                         customer_history: Dict) -> ResolutionSuggestion:
        """Suggest resolution for refund pending disputes"""
        
        db_check = classification.db_cross_check
        
        # If transaction is cancelled/failed, should have auto-refund
        if db_check.get("found", False) and db_check.get("status") in ["CANCELLED", "FAILED"]:
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="MANUAL_REVIEW",
                justification=f"Transaction status is {db_check['status']} but refund appears pending. Check refund processing system.",
                priority="MEDIUM",
                estimated_resolution_time="1-2 business days",
                required_approvals=["LEVEL_1_SUPPORT"],
                additional_checks=["Refund system status", "Gateway refund logs", "Process manual refund if needed"],
                confidence=0.8
            )
        
        # Standard refund inquiry
        else:
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="MANUAL_REVIEW",
                justification="Customer inquiring about refund status. Verify refund eligibility and processing timeline.",
                priority="LOW",
                estimated_resolution_time="1-3 business days",
                required_approvals=["LEVEL_1_SUPPORT"],
                additional_checks=["Check refund policy", "Verify refund timeline", "Customer communication"],
                confidence=0.7
            )
    
    def _suggest_others_resolution(self, classification: ClassificationResult) -> ResolutionSuggestion:
        """Fallback resolution for unclassified disputes"""
        
        return ResolutionSuggestion(
            dispute_id=classification.dispute_id,
            suggested_action="MANUAL_REVIEW",
            justification="Dispute does not fit standard categories. Manual review required to understand customer concern.",
            priority="MEDIUM",
            estimated_resolution_time="2-4 business days",
            required_approvals=["LEVEL_1_SUPPORT"],
            additional_checks=["Detailed case analysis", "Customer clarification", "Category reassignment"],
            confidence=0.5
        )
    
    def save_resolutions_to_db(self, resolutions: List[ResolutionSuggestion]) -> bool:
        """Save resolution suggestions to database"""
        try:
            conn = self._connect_db()
            cursor = conn.cursor()
            
            current_timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
            for resolution in resolutions:
                cursor.execute("""
                    INSERT INTO dispute_resolutions 
                    (dispute_id, suggested_action, justification, priority, estimated_resolution_time, confidence, processing_timestamp)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    resolution.dispute_id,
                    resolution.suggested_action,
                    resolution.justification,
                    resolution.priority,
                    resolution.estimated_resolution_time,
                    resolution.confidence,
                    current_timestamp
                ))
            
            conn.commit()
            conn.close()
            return True
            
        except Exception as e:
            print(f"Error saving resolutions to database: {e}")
            return False
    
    def suggest_resolution(self, classification: ClassificationResult) -> ResolutionSuggestion:
        """
        Main method to suggest resolution based on classification.
        """
        try:
            # --- Step 1: Reliably fetch core dispute and transaction info ---
            # This is more robust than digging into the db_cross_check dictionary.
            conn = self._connect_db()
            dispute_info = pd.read_sql("SELECT * FROM disputes WHERE dispute_id = ?", conn, params=[classification.dispute_id])
            
            if dispute_info.empty:
                raise ValueError(f"Dispute ID {classification.dispute_id} not found in the database.")
            
            customer_id = dispute_info.iloc[0]['customer_id']
            txn_id = dispute_info.iloc[0]['txn_id']
            
            # Fetch transaction details to get merchant info
            txn_info = pd.read_sql("SELECT merchant FROM transactions WHERE txn_id = ?", conn, params=[txn_id])
            conn.close()
            
            merchant = txn_info.iloc[0]['merchant'] if not txn_info.empty else None

            # --- Step 2: Gather historical context ---
            customer_history = self._check_customer_history(customer_id)
            merchant_history = self._check_merchant_history(merchant) if merchant else {}
            
            # --- Step 3: Route to the appropriate logic using a handler map ---
            # This is cleaner and more extensible than a long if/elif chain.
            category_handler_map = {
                "DUPLICATE_CHARGE": self._suggest_duplicate_charge_resolution,
                "FAILED_TRANSACTION": self._suggest_failed_transaction_resolution,
                "FRAUD": self._suggest_fraud_resolution,
                "REFUND_PENDING": self._suggest_refund_pending_resolution,
                "OTHERS": self._suggest_others_resolution
            }
            
            # Get the correct handler function for the predicted category,
            # defaulting to the 'OTHERS' handler if not found.
            handler = category_handler_map.get(classification.predicted_category, self._suggest_others_resolution)
            
            # Pass the necessary context to the handler based on function signature
            if classification.predicted_category == "FRAUD":
                return handler(classification, customer_history, merchant_history)
            elif classification.predicted_category == "OTHERS":
                return handler(classification)
            else:
                return handler(classification, customer_history)
        
        except Exception as e:
            # Fallback resolution in case of any errors during processing
            return ResolutionSuggestion(
                dispute_id=classification.dispute_id,
                suggested_action="MANUAL_REVIEW",
                justification=f"Critical error in resolution processing: {str(e)}. Requires immediate manual review.",
                priority="HIGH", # Errors should be high priority
                estimated_resolution_time="1 business day",
                required_approvals=["LEVEL_2_SUPPORT"],
                additional_checks=["Investigate system error logs", "Manual case review"],
                confidence=0.2
            )
    
    def process_all_disputes(self, dispute_ids: Optional[List[str]] = None, save_to_db: bool = True) -> List[ResolutionSuggestion]:
        """
        Process all disputes (or a specific list) and generate resolution suggestions.
        Args:
            dispute_ids: Optional list of specific dispute IDs to process
            save_to_db: Whether to save results to database
        Returns:
            List of ResolutionSuggestion objects
        """
        # Get classifications for all disputes or just the specified IDs
        classifications = self.classifier.classify_disputes(dispute_ids, save_to_db=save_to_db)
        
        # Use a more concise and efficient list comprehension to generate resolutions
        if not classifications:
            return []
            
        resolutions = [self.suggest_resolution(c) for c in classifications]
        
        # Save to database if requested
        if save_to_db and resolutions:
            self.save_resolutions_to_db(resolutions)
        
        return resolutions
    
    def get_resolution_stats(self) -> Dict[str, any]:
        """Get statistics about resolution suggestions"""
        resolutions = self.process_all_disputes()
        
        if not resolutions:
            return {}
        
        action_counts = {}
        priority_counts = {}
        confidence_scores = []
        
        for resolution in resolutions:
            action = resolution.suggested_action
            priority = resolution.priority
            
            action_counts[action] = action_counts.get(action, 0) + 1
            priority_counts[priority] = priority_counts.get(priority, 0) + 1
            confidence_scores.append(resolution.confidence)
        
        return {
            "total_resolutions": len(resolutions),
            "action_distribution": action_counts,
            "priority_distribution": priority_counts,
            "average_confidence": sum(confidence_scores) / len(confidence_scores),
            "high_priority_count": priority_counts.get("HIGH", 0),
            "auto_actionable": action_counts.get("AUTO_REFUND", 0)
        }
    
    def export_resolutions(self, filename: str = None) -> str:
        """Export resolution suggestions to CSV with timestamp in outputs folder"""
        try:
            resolutions = self.process_all_disputes(save_to_db=True)
            
            if not resolutions:
                return "No resolution suggestions to export"
            
            # Generate filename with timestamp if not provided
            if filename is None:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"resolutions_{timestamp}.csv"
            
            # Ensure outputs directory exists
            outputs_dir = Path("outputs")
            outputs_dir.mkdir(exist_ok=True)
            
            # Full path for export
            full_path = outputs_dir / filename
            
            export_data = []
            for resolution in resolutions:
                export_data.append({
                    'dispute_id': resolution.dispute_id,
                    'suggested_action': resolution.suggested_action,
                    'justification': resolution.justification
                })
            
            df = pd.DataFrame(export_data)
            df.to_csv(full_path, index=False)
            
            print(f"✅ Resolution suggestions exported to: {full_path}")
            return str(full_path)
            
        except Exception as e:
            error_msg = f"Error exporting resolutions: {e}"
            print(f"❌ {error_msg}")
            return error_msg    


# Testing function
def test_resolution_engine():
    """Test the resolution engine"""
    print("🔧 Testing Resolution Engine")
    print("=" * 50)
    
    engine = ResolutionEngine()
    
    # Test with real dispute data
    resolutions = engine.process_all_disputes()
    
    print(f"\nProcessed {len(resolutions)} disputes:")
    
    for i, resolution in enumerate(resolutions[:5], 1):  # Show first 5
        print(f"\n{i}. Dispute {resolution.dispute_id}")
        print(f"   Action: {resolution.suggested_action}")
        print(f"   Priority: {resolution.priority}")
        print(f"   Confidence: {resolution.confidence:.2f}")
        print(f"   Justification: {resolution.justification}")
        print(f"   Est. Time: {resolution.estimated_resolution_time}")
    
    # Show statistics
    stats = engine.get_resolution_stats()
    print(f"\n📊 Resolution Statistics:")
    print(f"Total resolutions: {stats.get('total_resolutions', 0)}")
    print(f"Action distribution: {stats.get('action_distribution', {})}")
    print(f"Priority distribution: {stats.get('priority_distribution', {})}")
    print(f"Average confidence: {stats.get('average_confidence', 0):.2f}")
    print(f"High priority cases: {stats.get('high_priority_count', 0)}")


if __name__ == "__main__":
    test_resolution_engine()