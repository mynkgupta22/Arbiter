"""
Database setup script for Fintech Dispute Resolution System
Creates SQLite database with disputes and transactions tables
"""

import sqlite3
import pandas as pd
import os
from pathlib import Path
from datetime import datetime

class DatabaseSetup:
    def __init__(self, db_path: str = "data/disputes.db"):
        """Initialize database setup with given path"""
        self.db_path = db_path
        self.data_dir = Path("data")
        
    def create_database(self):
        """Create SQLite database and tables"""
        # Ensure data directory exists
        self.data_dir.mkdir(exist_ok=True)
        
        # Connect to SQLite database (creates if doesn't exist)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Create disputes table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS disputes (
                dispute_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL,
                txn_id TEXT NOT NULL,
                description TEXT NOT NULL,
                txn_type TEXT NOT NULL,
                channel TEXT NOT NULL,
                amount REAL NOT NULL,
                created_at DATETIME NOT NULL,
                predicted_category TEXT,
                confidence REAL,
                explanation TEXT,
                processing_timestamp DATETIME
            )
        ''')
        
        # Create transactions table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS transactions (
                txn_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                timestamp DATETIME NOT NULL,
                channel TEXT NOT NULL,
                merchant TEXT NOT NULL
            )
        ''')
        
        # Create dispute_resolutions table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS dispute_resolutions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dispute_id TEXT NOT NULL,
                suggested_action TEXT NOT NULL,
                justification TEXT NOT NULL,
                priority TEXT,
                estimated_resolution_time TEXT,
                confidence REAL,
                processing_timestamp DATETIME NOT NULL,
                FOREIGN KEY (dispute_id) REFERENCES disputes (dispute_id)
            )
        ''')
        
        # Create audit log table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                user_query TEXT,
                action_type TEXT,
                dispute_id TEXT,
                classification_result TEXT,
                resolution_suggestion TEXT,
                sql_query TEXT,
                confidence REAL,
                explanation TEXT
            )
        ''')
        
        # Create indexes for better performance
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_disputes_customer ON disputes(customer_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_disputes_txn ON disputes(txn_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_disputes_category ON disputes(predicted_category)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_transactions_customer ON transactions(customer_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_transactions_status ON transactions(status)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_log(timestamp)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_resolutions_dispute ON dispute_resolutions(dispute_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_resolutions_action ON dispute_resolutions(suggested_action)')
        
        conn.commit()
        conn.close()
        print(f"✅ Database created successfully at {self.db_path}")
        
    def load_csv_data(self):
        """Load data from CSV files into database"""
        try:
            # Load disputes data
            disputes_file = self.data_dir / "disputes.csv"
            if disputes_file.exists():
                disputes_df = pd.read_csv(disputes_file)
                
                # Connect to database
                conn = sqlite3.connect(self.db_path)
                
                # Insert disputes data (replace if exists)
                disputes_df.to_sql('disputes', conn, if_exists='replace', index=False)
                print(f"✅ Loaded {len(disputes_df)} dispute records")
                
                # Load transactions data
                transactions_file = self.data_dir / "transactions.csv"
                if transactions_file.exists():
                    transactions_df = pd.read_csv(transactions_file)
                    transactions_df.to_sql('transactions', conn, if_exists='replace', index=False)
                    print(f"✅ Loaded {len(transactions_df)} transaction records")
                else:
                    print("⚠️ transactions.csv not found")
                
                conn.close()
                
            else:
                print("⚠️ disputes.csv not found")
                
        except Exception as e:
            print(f"❌ Error loading CSV data: {e}")
            
    def verify_data(self):
        """Verify that data was loaded correctly"""
        try:
            conn = sqlite3.connect(self.db_path)
            
            # Check disputes table
            disputes_count = pd.read_sql("SELECT COUNT(*) as count FROM disputes", conn).iloc[0]['count']
            print(f"📊 Disputes table: {disputes_count} records")
            
            # Check transactions table
            transactions_count = pd.read_sql("SELECT COUNT(*) as count FROM transactions", conn).iloc[0]['count']
            print(f"📊 Transactions table: {transactions_count} records")
            
            # Show sample data
            print("\n📋 Sample disputes:")
            sample_disputes = pd.read_sql("SELECT dispute_id, customer_id, description, amount FROM disputes LIMIT 3", conn)
            print(sample_disputes.to_string(index=False))
            
            print("\n📋 Sample transactions:")
            sample_transactions = pd.read_sql("SELECT txn_id, customer_id, amount, status, merchant FROM transactions LIMIT 3", conn)
            print(sample_transactions.to_string(index=False))
            
            conn.close()
            
        except Exception as e:
            print(f"❌ Error verifying data: {e}")
            
    def setup_complete_database(self):
        """Complete database setup process"""
        print("🚀 Starting database setup...")
        self.create_database()
        self.load_csv_data()
        self.verify_data()
        print("✅ Database setup completed successfully!")

if __name__ == "__main__":
    # Initialize and setup database
    db_setup = DatabaseSetup()
    db_setup.setup_complete_database()