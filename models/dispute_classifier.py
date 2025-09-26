"""
Rule-based Dispute Classifier with Fuzzy Matching
Uses rapidfuzz for intelligent keyword matching and confidence scoring
"""

import sqlite3
import pandas as pd
from rapidfuzz import fuzz, process
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
import re
import sys
import os
from models.fuzzy_duplicate_detector import FuzzyDuplicateDetector, DuplicateMatch

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import (
    DISPUTE_CATEGORIES, 
    DATABASE_PATH, 
    FUZZY_MATCH_THRESHOLD,
    DUPLICATE_TIME_WINDOW_MINUTES
)


@dataclass
class ClassificationResult:
    """Data class for classification results"""
    dispute_id: str
    predicted_category: str
    confidence: float
    explanation: str
    matched_keywords: List[str]
    db_cross_check: Dict[str, any]


class DisputeClassifier:
    """Rule-based classifier with fuzzy matching for dispute categorization"""
    
    def __init__(self, db_path: str = None):
        """Initialize classifier with database connection"""
        self.db_path = db_path or str(DATABASE_PATH)
        self.categories = DISPUTE_CATEGORIES
        self.fuzzy_threshold = FUZZY_MATCH_THRESHOLD
        self.fuzzy_detector = FuzzyDuplicateDetector(self.db_path)

        
    def _connect_db(self) -> sqlite3.Connection:
        """Create database connection"""
        return sqlite3.connect(self.db_path)
    
    def _fuzzy_match_keywords(self, description: str, keywords: List[str]) -> Tuple[float, List[str]]:
        """
        Use fuzzy matching to find keyword matches in description
        Returns: (max_score, matched_keywords)
        """
        if not keywords:
            return 0.0, []
        
        description_lower = description.lower()
        matched_keywords = []
        scores = []
        
        for keyword in keywords:
            # Check for exact substring match first (higher priority)
            if keyword.lower() in description_lower:
                scores.append(100.0)
                matched_keywords.append(keyword)
                continue
            
            # Use fuzzy matching for partial matches
            score = fuzz.partial_ratio(keyword.lower(), description_lower)
            if score >= self.fuzzy_threshold:
                scores.append(score)
                matched_keywords.append(keyword)
        
        max_score = max(scores) if scores else 0.0
        return max_score, matched_keywords
    
    def _check_duplicate_transactions(self, customer_id: str, amount: float, 
                                    timestamp: str) -> Dict[str, any]:
        """Check for duplicate transactions in database"""
        try:
            conn = self._connect_db()
            
            # Convert timestamp to datetime for comparison
            dispute_time = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S")
            time_window_start = dispute_time - timedelta(minutes=DUPLICATE_TIME_WINDOW_MINUTES)
            time_window_end = dispute_time + timedelta(minutes=DUPLICATE_TIME_WINDOW_MINUTES)
            
            query = """
                SELECT txn_id, amount, status, timestamp, merchant 
                FROM transactions 
                WHERE customer_id = ? AND amount = ? 
                AND timestamp BETWEEN ? AND ?
                ORDER BY timestamp
            """
            
            result = pd.read_sql(
                query, 
                conn, 
                params=[
                    customer_id, 
                    amount, 
                    time_window_start.strftime("%Y-%m-%d %H:%M:%S"),
                    time_window_end.strftime("%Y-%m-%d %H:%M:%S")
                ]
            )
            
            conn.close()
            
            return {
                "duplicate_count": len(result),
                "transactions": result.to_dict('records') if not result.empty else [],
                "has_duplicates": len(result) > 1
            }
            
        except Exception as e:
            return {"error": str(e), "duplicate_count": 0, "has_duplicates": False}
    
    def _check_transaction_status(self, txn_id: str) -> Dict[str, any]:
        """Check transaction status in database"""
        try:
            conn = self._connect_db()
            
            query = """
                SELECT txn_id, status, amount, timestamp, merchant
                FROM transactions 
                WHERE txn_id = ?
            """
            
            result = pd.read_sql(query, conn, params=[txn_id])
            conn.close()
            
            if not result.empty:
                return {
                    "found": True,
                    "status": result.iloc[0]['status'],
                    "amount": result.iloc[0]['amount'],
                    "timestamp": result.iloc[0]['timestamp'],
                    "merchant": result.iloc[0]['merchant']
                }
            else:
                return {"found": False}
                
        except Exception as e:
            return {"found": False, "error": str(e)}
    
    def _classify_single_dispute(self, dispute_row: pd.Series) -> ClassificationResult:
        """Classify a single dispute record (Corrected Version)"""
        # --- Step 1: Extract dispute details ---
        dispute_id = dispute_row['dispute_id']
        description = dispute_row['description']
        txn_id = dispute_row['txn_id']
        
        # --- Step 2: Initial classification based on keywords ---
        best_category = "OTHERS"
        best_score = 0.0
        best_keywords = []
        explanation = "No strong keyword matches found"
        
        for category, config in self.categories.items():
            if category == "OTHERS":
                continue
                
            score, matched_keywords = self._fuzzy_match_keywords(
                description, config['keywords']
            )
            
            if score >= config['confidence_threshold'] and score > best_score:
                best_category = category
                best_score = score
                best_keywords = matched_keywords
        
        # --- Step 3: Refine score based on database cross-checks ---
        db_cross_check = {}
        # Initialize final_score with the keyword-based score.
        # This will be adjusted by the logic below.
        final_score = best_score
        
        if best_category == "DUPLICATE_CHARGE":
            potential_duplicates = self.fuzzy_detector.find_duplicates_for_transaction(dispute_row)
            db_cross_check = {
                "has_duplicates": len(potential_duplicates) > 0,
                "duplicate_count": len(potential_duplicates),
                "matches": potential_duplicates
            }
            
            if db_cross_check["has_duplicates"]:
                best_match = max(potential_duplicates, key=lambda d: d.similarity_score)
                explanation = (f"Fuzzy duplicate detection found {len(potential_duplicates)} potential match(es). "
                               f"Best match has a {best_match.similarity_score:.1f}% similarity score.")
                # Combine keyword score and DB evidence for a more reliable final score
                final_score = (best_score * 0.5) + (best_match.similarity_score * 0.5)
            else:
                explanation = "Possible duplicate based on keywords, but fuzzy detection found no strong matches in DB."
                # Reduce confidence as there's no DB proof
                final_score = best_score * 0.7
                
        elif best_category == "FAILED_TRANSACTION":
            txn_info = self._check_transaction_status(txn_id)
            db_cross_check = txn_info
            
            if txn_info.get("found") and txn_info.get("status") in ["FAILED", "CANCELLED"]:
                explanation = f"Failed transaction confirmed in DB with status: {txn_info['status']}."
                # Set a high, confident score based on strong DB evidence
                final_score = 95.0
            elif txn_info.get("found") and txn_info.get("status") == "SUCCESS":
                explanation = "Transaction shows SUCCESS in DB but customer reports failure."
                # Reduce confidence as DB contradicts the claim
                final_score *= 0.8
            else:
                explanation = "Failed transaction based on description. Transaction not found in DB."
                # Reduce confidence due to lack of DB evidence
                final_score *= 0.7
                
        elif best_category == "FRAUD":
            txn_info = self._check_transaction_status(txn_id)
            db_cross_check = txn_info
            explanation = f"Potential fraud detected based on keywords like: {', '.join(best_keywords)}. Requires immediate investigation."
            # Fraud is high priority; boost score but don't assume 100%
            final_score = max(best_score, 90.0)
            
        elif best_category == "REFUND_PENDING":
            txn_info = self._check_transaction_status(txn_id)
            db_cross_check = txn_info
            
            if txn_info.get("found") and txn_info.get("status") in ["CANCELLED", "FAILED"]:
                explanation = f"Customer is asking for a refund on a transaction that is already {txn_info['status']}."
                # High confidence that this is a valid refund inquiry
                final_score = max(best_score, 85.0)
            else:
                explanation = f"Customer requesting refund. Keywords: {', '.join(best_keywords)}."
                # No change to final_score; confidence is based purely on keywords
                final_score = best_score
        
        # --- Step 4: Final confidence calculation and categorization ---
        # THIS IS THE KEY FIX: Use final_score, not best_score
        final_confidence = final_score / 100.0
        
        if best_category == "OTHERS" or final_confidence < 0.5:
            best_category = "OTHERS"
            explanation = "Could not confidently classify dispute into standard categories."
            final_confidence = 0.3
            best_keywords = []
        
        return ClassificationResult(
            dispute_id=dispute_id,
            predicted_category=best_category,
            confidence=final_confidence,
            explanation=explanation,
            matched_keywords=best_keywords,
            db_cross_check=db_cross_check
        )
    
    def save_classification_to_db(self, results: List[ClassificationResult]) -> bool:
        """Save classification results to database"""
        try:
            conn = self._connect_db()
            cursor = conn.cursor()
            
            current_timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
            for result in results:
                cursor.execute("""
                    UPDATE disputes 
                    SET predicted_category = ?, confidence = ?, explanation = ?, processing_timestamp = ?
                    WHERE dispute_id = ?
                """, (
                    result.predicted_category,
                    result.confidence,
                    result.explanation,
                    current_timestamp,
                    result.dispute_id
                ))
            
            conn.commit()
            conn.close()
            return True
            
        except Exception as e:
            print(f"Error saving classification to database: {e}")
            return False
    def classify_disputes(self, dispute_ids: Optional[List[str]] = None, save_to_db: bool = True) -> List[ClassificationResult]:
        """
        Classify all disputes or specific dispute IDs
        Args:
            dispute_ids: Optional list of specific dispute IDs to classify
            save_to_db: Whether to save results to database
        Returns:
            List of ClassificationResult objects
        """
        try:
            conn = self._connect_db()
            
            if dispute_ids:
                # Classify specific disputes
                placeholders = ','.join(['?' for _ in dispute_ids])
                query = f"SELECT * FROM disputes WHERE dispute_id IN ({placeholders})"
                disputes_df = pd.read_sql(query, conn, params=dispute_ids)
            else:
                # Classify all disputes
                disputes_df = pd.read_sql("SELECT * FROM disputes", conn)
            
            conn.close()
            
            if disputes_df.empty:
                return []
            
            results = []
            for _, row in disputes_df.iterrows():
                result = self._classify_single_dispute(row)
                results.append(result)
            
            # Save to database if requested
            if save_to_db and results:
                self.save_classification_to_db(results)
            
            return results
            
        except Exception as e:
            print(f"Error classifying disputes: {e}")
            return []
    
    def classify_single_text(self, description: str, customer_id: str = None, 
                           amount: float = None) -> ClassificationResult:
        """
        Classify a single dispute description (for real-time classification)
        """
        # Create a mock dispute row for classification
        mock_dispute = pd.Series({
            'dispute_id': 'TEMP_001',
            'description': description,
            'customer_id': customer_id or 'UNKNOWN',
            'txn_id': 'UNKNOWN',
            'amount': amount or 0.0,
            'created_at': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        })
        
        return self._classify_single_dispute(mock_dispute)
    
    def get_classification_stats(self) -> Dict[str, any]:
        """Get statistics about classification results"""
        results = self.classify_disputes()
        
        if not results:
            return {}
        
        category_counts = {}
        confidence_scores = []
        
        for result in results:
            category = result.predicted_category
            category_counts[category] = category_counts.get(category, 0) + 1
            confidence_scores.append(result.confidence)
        
        return {
            "total_disputes": len(results),
            "category_distribution": category_counts,
            "average_confidence": sum(confidence_scores) / len(confidence_scores),
            "high_confidence_count": len([c for c in confidence_scores if c >= 0.8]),
            "low_confidence_count": len([c for c in confidence_scores if c < 0.5])
        }
    
    def export_classified_disputes(self, filename: str = None) -> str:
        """Export classification results to CSV with timestamp in outputs folder"""
        try:
            results = self.classify_disputes(save_to_db=True)
            
            if not results:
                return "No classification results to export"
            
            # Generate filename with timestamp if not provided
            if filename is None:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"classified_disputes_{timestamp}.csv"
            
            # Ensure outputs directory exists
            outputs_dir = Path("outputs")
            outputs_dir.mkdir(exist_ok=True)
            
            # Full path for export
            full_path = outputs_dir / filename
            
            export_data = []
            for result in results:
                export_data.append({
                    'dispute_id': result.dispute_id,
                    'predicted_category': result.predicted_category,
                    'confidence': result.confidence,
                    'explanation': result.explanation
                })
            
            df = pd.DataFrame(export_data)
            df.to_csv(full_path, index=False)
            
            print(f"✅ Classification results exported to: {full_path}")
            return str(full_path)
            
        except Exception as e:
            error_msg = f"Error exporting classified disputes: {e}"
            print(f"❌ {error_msg}")
            return error_msg    


# Utility function for testing
def test_classifier():
    """Test the classifier with sample data"""
    classifier = DisputeClassifier()
    
    # Test with a few sample descriptions
    test_cases = [
        "I got charged twice for the same UPI payment",
        "My NEFT failed but money is not refunded", 
        "I did not make this payment. This is fraud.",
        "Still waiting for refund after canceled transaction"
    ]
    
    print("🧪 Testing Dispute Classifier")
    print("=" * 50)
    
    for i, description in enumerate(test_cases, 1):
        result = classifier.classify_single_text(description)
        print(f"\nTest {i}: {description}")
        print(f"Category: {result.predicted_category}")
        print(f"Confidence: {result.confidence:.2f}")
        print(f"Explanation: {result.explanation}")
        print(f"Keywords: {result.matched_keywords}")
    
    # Get overall stats
    stats = classifier.get_classification_stats()
    print(f"\n📊 Classification Statistics:")
    print(f"Total disputes: {stats.get('total_disputes', 0)}")
    print(f"Category distribution: {stats.get('category_distribution', {})}")
    print(f"Average confidence: {stats.get('average_confidence', 0):.2f}")


if __name__ == "__main__":
    test_classifier()