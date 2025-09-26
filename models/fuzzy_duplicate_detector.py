"""
Fuzzy Duplicate Detection System
Advanced duplicate transaction detection using fuzzy matching algorithms
"""

import sqlite3
import pandas as pd
import numpy as np
from rapidfuzz import fuzz, process
from typing import Dict, List, Tuple, Optional, Any
from dataclasses import dataclass
from datetime import datetime, timedelta
import sys
import os

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import DATABASE_PATH, FUZZY_MATCH_THRESHOLD, DUPLICATE_TIME_WINDOW_MINUTES


@dataclass
class DuplicateMatch:
    """Data class for duplicate transaction matches"""
    txn_id_1: str
    txn_id_2: str
    customer_id: str
    similarity_score: float
    match_type: str
    time_difference_minutes: float
    amount_difference: float
    merchant_similarity: float
    channel_match: bool
    confidence: float
    details: Dict[str, Any]


class FuzzyDuplicateDetector:
    """Advanced fuzzy duplicate detection system"""
    
    def __init__(self, db_path: str = None):
        """Initialize fuzzy duplicate detector"""
        self.db_path = db_path or str(DATABASE_PATH)
        self.fuzzy_threshold = FUZZY_MATCH_THRESHOLD
        self.time_window = DUPLICATE_TIME_WINDOW_MINUTES
        
        # Similarity thresholds
        self.thresholds = {
            "high_similarity": 90,
            "medium_similarity": 75,
            "low_similarity": 60
        }
        
        # Tunable weights for the composite score
        self.weights = {
            'time': 0.25,
            'amount': 0.35,
            'merchant': 0.20,
            'channel': 0.10,
            'status': 0.10
        }
    
    def _connect_db(self) -> sqlite3.Connection:
        """Create database connection"""
        return sqlite3.connect(self.db_path)
    
    def _calculate_merchant_similarity(self, merchant1: str, merchant2: str) -> float:
        """Calculate similarity between merchant strings"""
        if pd.isna(merchant1) or pd.isna(merchant2):
            return 0.0
        
        # Extract merchant name from format like "UPI@StoreA"
        def extract_merchant_name(merchant: str) -> str:
            return merchant.split("@")[-1] if "@" in merchant else merchant
        name1, name2 = extract_merchant_name(str(merchant1)), extract_merchant_name(str(merchant2))
        return fuzz.ratio(name1.lower(), name2.lower())
    
    def _calculate_time_similarity(self, time1: str, time2: str) -> Tuple[float, float]:
        """Calculate time difference and similarity score"""
        try:
            dt1 = datetime.strptime(time1, "%Y-%m-%d %H:%M:%S")
            dt2 = datetime.strptime(time2, "%Y-%m-%d %H:%M:%S")
            
            time_diff_minutes = abs((dt1 - dt2).total_seconds() / 60)
            
            # Time similarity decreases as time difference increases
            if time_diff_minutes <= 1: time_similarity = 100
            elif time_diff_minutes <= 5: time_similarity = 90
            elif time_diff_minutes <= 15: time_similarity = 70
            elif time_diff_minutes <= 60: time_similarity = 50
            else: time_similarity = max(0, 50 - (time_diff_minutes - 60) / 10)
            return time_diff_minutes, time_similarity
            
            
        except Exception:
            return float('inf'), 0.0
    
    def _calculate_amount_similarity(self, amount1: float, amount2: float) -> Tuple[float, float]:
        """Calculate amount difference and similarity score"""
        try:
            amount_diff = abs(float(amount1) - float(amount2))
            
            # Exact match
            if amount_diff == 0:
                return 0.0, 100.0
            
            # Small differences might be rounding errors
            if amount_diff <= 0.01:
                return amount_diff, 95.0
            
            # Calculate percentage difference
            avg_amount = (float(amount1) + float(amount2)) / 2
            if avg_amount > 0:
                percentage_diff = (amount_diff / avg_amount) * 100
                
                if percentage_diff <= 1:  # Within 1%
                    return amount_diff, 90.0
                elif percentage_diff <= 5:  # Within 5%
                    return amount_diff, 70.0
                else:
                    return amount_diff, max(0, 70 - percentage_diff)
            
            return amount_diff, 0.0
            
        except Exception:
            return float('inf'), 0.0
        
    def find_duplicates_for_transaction(self, dispute_row: pd.Series) -> List[DuplicateMatch]:
        """
        NEW: Finds potential duplicates for a single target transaction.
        This is the targeted method for the DisputeClassifier to call.
        """
        try:
            conn = self._connect_db()
            customer_id = dispute_row['customer_id']
            dispute_time = datetime.strptime(dispute_row['created_at'], "%Y-%m-%d %H:%M:%S")
            
            # Fetch a window of transactions around the dispute time to check against
            time_start = dispute_time - timedelta(minutes=self.time_window)
            time_end = dispute_time + timedelta(minutes=self.time_window)
            
            query = "SELECT * FROM transactions WHERE customer_id = ? AND timestamp BETWEEN ? AND ?"
            params = [customer_id, time_start.strftime("%Y-%m-%d %H:%M:%S"), time_end.strftime("%Y-%m-%d %H:%M:%S")]
            
            candidates_df = pd.read_sql(query, conn, params=params)
            conn.close()

            # Create a mock Series for the disputed transaction itself to compare
            disputed_txn_series = pd.Series({
                'txn_id': dispute_row['txn_id'],
                'customer_id': customer_id,
                'amount': dispute_row['amount'],
                'status': 'UNKNOWN', # Status is not in disputes table
                'timestamp': dispute_row['created_at'],
                'channel': 'UNKNOWN', # Channel is not in disputes table
                'merchant': 'UNKNOWN' # Merchant is not in disputes table
            })

            duplicates = []
            for _, candidate_txn in candidates_df.iterrows():
                # Don't compare the transaction to itself
                if candidate_txn['txn_id'] == disputed_txn_series['txn_id']:
                    continue
                
                # We need to get merchant/channel info for the original transaction
                # For simplicity, we'll use the candidate's info as a proxy if missing
                if disputed_txn_series['merchant'] == 'UNKNOWN':
                    disputed_txn_series['merchant'] = candidate_txn['merchant']
                if disputed_txn_series['channel'] == 'UNKNOWN':
                    disputed_txn_series['channel'] = candidate_txn['channel']

                match = self._calculate_composite_similarity(disputed_txn_series, candidate_txn)
                if match:
                    duplicates.append(match)
            
            return duplicates
        except Exception as e:
            print(f"Error finding duplicates for transaction {dispute_row['txn_id']}: {e}")
            return []
    
    
    def _calculate_composite_similarity(self, txn1: pd.Series, txn2: pd.Series) -> DuplicateMatch:
        """Calculate composite similarity score between two transactions"""
        
        # Basic checks
        if txn1['customer_id'] != txn2['customer_id']:
            return None  # Different customers can't have duplicates
        
        # Time similarity
        time_diff, time_similarity = self._calculate_time_similarity(
            txn1['timestamp'], txn2['timestamp']
        )
        
        # Skip if outside time window
        if time_diff > self.time_window:
            return None
        
        # Amount similarity
        amount_diff, amount_similarity = self._calculate_amount_similarity(
            txn1['amount'], txn2['amount']
        )
        
        # Merchant similarity
        merchant_similarity = self._calculate_merchant_similarity(
            txn1['merchant'], txn2['merchant']
        )
        
        # Channel match
        channel_match = txn1['channel'] == txn2['channel']
        channel_score = 100.0 if channel_match else 0.0
        
        # Status consideration
        status_match = txn1['status'] == txn2['status']
        status_score = 100.0 if status_match else 50.0  # Different statuses might still be duplicates
        
        # Calculate weighted composite score
        weights = {
            'time': 0.25,
            'amount': 0.35,
            'merchant': 0.20,
            'channel': 0.10,
            'status': 0.10
        }
        
        composite_score = (
            time_similarity * weights['time'] +
            amount_similarity * weights['amount'] +
            merchant_similarity * weights['merchant'] +
            channel_score * weights['channel'] +
            status_score * weights['status']
        )
        
        # Determine match type
        if composite_score >= self.thresholds['exact_match']:
            match_type = "EXACT"
            confidence = 0.95
        elif composite_score >= self.thresholds['high_similarity']:
            match_type = "FUZZY_HIGH"
            confidence = 0.85
        elif composite_score >= self.thresholds['medium_similarity']:
            match_type = "FUZZY_MEDIUM"
            confidence = 0.70
        elif composite_score >= self.thresholds['low_similarity']:
            match_type = "FUZZY_LOW"
            confidence = 0.50
        else:
            return None  # Below threshold
        
        return DuplicateMatch(
            txn_id_1=txn1['txn_id'],
            txn_id_2=txn2['txn_id'],
            customer_id=txn1['customer_id'],
            similarity_score=composite_score,
            match_type=match_type,
            time_difference_minutes=time_diff,
            amount_difference=amount_diff,
            merchant_similarity=merchant_similarity,
            channel_match=channel_match,
            confidence=confidence,
            details={
                'time_similarity': time_similarity,
                'amount_similarity': amount_similarity,
                'merchant_similarity': merchant_similarity,
                'channel_score': channel_score,
                'status_score': status_score,
                'weights_used': weights,
                'txn1_status': txn1['status'],
                'txn2_status': txn2['status']
            }
        )
    
    def detect_duplicates_for_customer(self, customer_id: str) -> List[DuplicateMatch]:
        """Detect duplicates for a specific customer"""
        try:
            conn = self._connect_db()
            
            # Get all transactions for customer
            query = """
                SELECT txn_id, customer_id, amount, status, timestamp, channel, merchant
                FROM transactions 
                WHERE customer_id = ?
                ORDER BY timestamp
            """
            
            txns_df = pd.read_sql(query, conn, params=[customer_id])
            conn.close()
            
            if len(txns_df) < 2:
                return []
            
            duplicates = []
            
            # Compare each transaction with every other transaction
            for i in range(len(txns_df)):
                txn1 = txns_df.iloc[i]
                dt1 = datetime.strptime(txn1['timestamp'], "%Y-%m-%d %H:%M:%S")
                
                for j in range(i + 1, len(txns_df)):
                    txn2 = txns_df.iloc[j]
                    dt2 = datetime.strptime(txn2['timestamp'], "%Y-%m-%d %H:%M:%S")
                    
                    time_diff_minutes = (dt2 - dt1).total_seconds() / 60
                    if time_diff_minutes > self.time_window:
                        break # No further transactions will be in the window
                    
                    duplicate_match = self._calculate_composite_similarity(txn1, txn2)
                    if duplicate_match:
                        duplicates.append(duplicate_match)
            return duplicates
            
        except Exception as e:
            print(f"Error detecting duplicates for customer {customer_id}: {e}")
            return []
    
    def detect_all_duplicates(self) -> List[DuplicateMatch]:
        """Detect all duplicate transactions in the database"""
        try:
            conn = self._connect_db()
            
            # Get all customers
            customers_df = pd.read_sql(
                "SELECT DISTINCT customer_id FROM transactions", conn
            )
            
            conn.close()
            
            all_duplicates = []
            
            for customer_id in customers_df['customer_id']:
                customer_duplicates = self.detect_duplicates_for_customer(customer_id)
                all_duplicates.extend(customer_duplicates)
            
            return all_duplicates
            
        except Exception as e:
            print(f"Error detecting all duplicates: {e}")
            return []
    
    def detect_duplicates_by_timeframe(self, start_time: str, end_time: str) -> List[DuplicateMatch]:
        """Detect duplicates within a specific timeframe"""
        try:
            conn = self._connect_db()
            
            query = """
                SELECT txn_id, customer_id, amount, status, timestamp, channel, merchant
                FROM transactions 
                WHERE timestamp BETWEEN ? AND ?
                ORDER BY customer_id, timestamp
            """
            
            txns_df = pd.read_sql(query, conn, params=[start_time, end_time], parse_dates=['timestamp'])
            conn.close()
            
            if len(txns_df) < 2:
                return []
            
            duplicates = []
            
            # Group by customer and process
            for customer_id, group in txns_df.groupby('customer_id'):
                if len(group) < 2:
                    continue
                
                # Compare transactions within the group
                for i in range(len(group)):
                    for j in range(i + 1, len(group)):
                        txn1 = group.iloc[i]
                        txn2 = group.iloc[j]
                        
                        duplicate_match = self._calculate_composite_similarity(txn1, txn2)
                        if duplicate_match:
                            duplicates.append(duplicate_match)
            
            return duplicates
            
        except Exception as e:
            print(f"Error detecting duplicates by timeframe: {e}")
            return []
    
    def get_duplicate_statistics(self) -> Dict[str, Any]:
        """Get statistics about detected duplicates"""
        duplicates = self.detect_all_duplicates()
        
        if not duplicates:
            return {"total_duplicates": 0}
        
        # Group by match type
        match_types = {}
        confidence_scores = []
        time_differences = []
        amount_differences = []
        
        for dup in duplicates:
            match_types[dup.match_type] = match_types.get(dup.match_type, 0) + 1
            confidence_scores.append(dup.confidence)
            time_differences.append(dup.time_difference_minutes)
            amount_differences.append(dup.amount_difference)
        
        # Customer with most duplicates
        customer_counts = {}
        for dup in duplicates:
            customer_counts[dup.customer_id] = customer_counts.get(dup.customer_id, 0) + 1
        
        return {
            "total_duplicates": len(duplicates),
            "match_type_distribution": match_types,
            "average_confidence": np.mean(confidence_scores),
            "average_time_difference_minutes": np.mean(time_differences),
            "average_amount_difference": np.mean(amount_differences),
            "customers_with_duplicates": len(customer_counts),
            "customer_with_most_duplicates": max(customer_counts.items(), key=lambda x: x[1]) if customer_counts else None
        }
    
    def export_duplicates_report(self, filename: str = None) -> str:
        """Export duplicate detection report to CSV"""
        try:
            duplicates = self.detect_all_duplicates()
            
            if not duplicates:
                return "No duplicates found to export"
            
            # Convert to DataFrame
            duplicate_data = []
            for dup in duplicates:
                duplicate_data.append({
                    'txn_id_1': dup.txn_id_1,
                    'txn_id_2': dup.txn_id_2,
                    'customer_id': dup.customer_id,
                    'similarity_score': dup.similarity_score,
                    'match_type': dup.match_type,
                    'confidence': dup.confidence,
                    'time_difference_minutes': dup.time_difference_minutes,
                    'amount_difference': dup.amount_difference,
                    'merchant_similarity': dup.merchant_similarity,
                    'channel_match': dup.channel_match
                })
            
            df = pd.DataFrame(duplicate_data)
            
            if not filename:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"duplicate_detection_report_{timestamp}.csv"
            
            df.to_csv(filename, index=False)
            return filename
            
        except Exception as e:
            return f"Error exporting duplicates report: {e}"
    
    def validate_known_duplicates(self) -> Dict[str, Any]:
        """Validate detection against known duplicates in the database"""
        try:
            conn = self._connect_db()
            
            # Find transactions with _DUP pattern (known duplicates from test data)
            known_duplicates_query = """
                SELECT t1.txn_id as original_txn, t2.txn_id as duplicate_txn, 
                       t1.customer_id, t1.amount, t1.timestamp
                FROM transactions t1
                JOIN transactions t2 ON t1.customer_id = t2.customer_id 
                    AND t1.amount = t2.amount 
                    AND t2.txn_id LIKE t1.txn_id || '_DUP%'
            """
            
            known_dups = pd.read_sql(known_duplicates_query, conn)
            conn.close()
            
            # Detect duplicates using our algorithm
            detected_duplicates = self.detect_all_duplicates()
            
            # Check how many known duplicates we detected
            detected_pairs = set()
            for dup in detected_duplicates:
                pair = tuple(sorted([dup.txn_id_1, dup.txn_id_2]))
                detected_pairs.add(pair)
            
            known_pairs = set()
            for _, row in known_dups.iterrows():
                pair = tuple(sorted([row['original_txn'], row['duplicate_txn']]))
                known_pairs.add(pair)
            
            correctly_detected = known_pairs.intersection(detected_pairs)
            missed = known_pairs - detected_pairs
            false_positives = detected_pairs - known_pairs
            
            return {
                "total_known_duplicates": len(known_pairs),
                "correctly_detected": len(correctly_detected),
                "missed": len(missed),
                "false_positives": len(false_positives),
                "precision": len(correctly_detected) / len(detected_pairs) if detected_pairs else 0,
                "recall": len(correctly_detected) / len(known_pairs) if known_pairs else 0,
                "missed_pairs": list(missed),
                "false_positive_pairs": list(false_positives)
            }
            
        except Exception as e:
            return {"error": str(e)}


# Testing function
def test_fuzzy_duplicate_detection():
    """Test the fuzzy duplicate detection system"""
    print("🔍 Testing Fuzzy Duplicate Detection")
    print("=" * 60)
    
    detector = FuzzyDuplicateDetector()
    
    # Test 1: Detect all duplicates
    print("1. Detecting all duplicates...")
    all_duplicates = detector.detect_all_duplicates()
    print(f"   Found {len(all_duplicates)} potential duplicate pairs")
    
    # Show first few duplicates
    for i, dup in enumerate(all_duplicates[:3], 1):
        print(f"\n   Duplicate {i}:")
        print(f"     Transactions: {dup.txn_id_1} ↔ {dup.txn_id_2}")
        print(f"     Customer: {dup.customer_id}")
        print(f"     Similarity: {dup.similarity_score:.1f}%")
        print(f"     Match Type: {dup.match_type}")
        print(f"     Confidence: {dup.confidence:.2f}")
        print(f"     Time Diff: {dup.time_difference_minutes:.1f} minutes")
        print(f"     Amount Diff: ${dup.amount_difference:.2f}")
    
    # Test 2: Get statistics
    print(f"\n2. Duplicate Detection Statistics:")
    stats = detector.get_duplicate_statistics()
    for key, value in stats.items():
        print(f"   {key}: {value}")
    
    # Test 3: Validate against known duplicates
    print(f"\n3. Validation against known duplicates:")
    validation = detector.validate_known_duplicates()
    for key, value in validation.items():
        if key not in ['missed_pairs', 'false_positive_pairs']:
            print(f"   {key}: {value}")
    
    # Test 4: Export report
    print(f"\n4. Exporting duplicate detection report...")
    report_file = detector.export_duplicates_report()
    print(f"   Report saved to: {report_file}")
    
    print("\n✅ Fuzzy duplicate detection testing completed!")


if __name__ == "__main__":
    test_fuzzy_duplicate_detection()