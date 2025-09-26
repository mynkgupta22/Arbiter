"""
LangChain SQL Agent for Natural Language to SQL Queries
"""

import os
import sqlite3
import pandas as pd
import json
from typing import Dict, List, Optional, Any, Union
from datetime import datetime
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langchain_community.utilities import SQLDatabase
from langchain_community.agent_toolkits import SQLDatabaseToolkit
from langchain_community.agent_toolkits.sql.base import create_sql_agent
from langchain.agents.agent_types import AgentType
from langchain_openai import ChatOpenAI
from langchain.callbacks.base import BaseCallbackHandler
from langchain.schema import AgentAction, AgentFinish
from dotenv import load_dotenv

from config.settings import DATABASE_PATH, SQL_AGENT_TEMPERATURE, MAX_ITERATIONS

# Load environment variables
load_dotenv()


# --- NEW: Callback Handler to capture intermediate results ---
class SQLResultCallbackHandler(BaseCallbackHandler):
    """Callback handler to capture the raw result from the SQL tool."""
    def __init__(self):
        self.sql_result = None

    def on_tool_end(self, output: str, **kwargs: Any) -> None:
        """Capture the output of the 'sql_db_query' tool."""
        # The SQLDatabaseToolkit formats the result as a string representation of a list of tuples.
        # We capture this string here to parse it later.
        self.sql_result = output


class SQLAgent:
    """Natural language to SQL query agent using LangChain"""
    
    def __init__(self, db_path: str = None, model_name: str = "gpt-3.5-turbo"):
        """Initialize SQL Agent with OpenAI and database connection"""
        self.db_path = db_path or str(DATABASE_PATH)
        self.model_name = model_name
        
        self.openai_api_key = os.getenv("OPENAI_API_KEY")
        if not self.openai_api_key:
            raise ValueError("OPENAI_API_KEY not found in environment variables. Please add it to .env file")
        
        self._setup_database()
        self._setup_llm()
        self._setup_agent()
        
    def _setup_database(self):
        """Setup SQLDatabase connection"""
        try:
            db_uri = f"sqlite:///{self.db_path}"
            # --- SECURITY WARNING ---
            # For production, it is CRITICAL to connect with a read-only user.
            # This prevents the agent from executing malicious DELETE, UPDATE, or DROP statements.
            # Example for PostgreSQL: "postgresql+psycopg2://readonly_user:password@host/dbname"
            self.db = SQLDatabase.from_uri(db_uri)
            
            tables = self.db.get_usable_table_names()
            print(f"✅ Connected to database. Available tables: {tables}")
            
        except Exception as e:
            raise Exception(f"Failed to connect to database: {e}")
    
    def _setup_llm(self):
        """Setup OpenAI LLM"""
        try:
            self.llm = ChatOpenAI(
                model=self.model_name,
                temperature=SQL_AGENT_TEMPERATURE,
                openai_api_key=self.openai_api_key
            )
            print(f"✅ OpenAI LLM initialized with model: {self.model_name}")
        except Exception as e:
            raise Exception(f"Failed to initialize OpenAI LLM: {e}")
    
    def _setup_agent(self):
        """Setup SQL Agent with toolkit"""
        try:
            toolkit = SQLDatabaseToolkit(db=self.db, llm=self.llm)
            
            # Custom prefix to help the agent understand the database better
            custom_prefix = """
            You are an agent designed to interact with a financial dispute database.
            Given an input question, create a syntactically correct {dialect} query to run, then look at the results of the query and return the answer.
            Unless the user specifies a specific number of examples they wish to obtain, always limit your query to at most {top_k} results.
            You can order the results by a relevant column to return the most interesting examples in the database.
            Never query for all the columns from a specific table, only ask for the relevant columns given the question.
            You have access to tools for interacting with the database.
            Only use the below tools. Only use the information returned by the below tools to construct your final answer.
            
            The database contains:
            - disputes table: dispute_id, customer_id, txn_id, description, amount, created_at,predicted_category, confidence, explaination
            - transactions table: txn_id, customer_id, amount, status, timestamp, channel, merchant
            - dispute_resolutions table: dispute_id, suggested_action, justification, priority, estimate_resolution_time,confidence
            
            For duplicate charge queries:
            - Multiple transactions with the same customer_id and amount indicate duplicates
            - Use COUNT(*) > 1 with GROUP BY customer_id, amount to find duplicates
            
            For fraud dispute queries:
            - Look for disputes with description containing 'fraud' keywords
            - Use: SELECT * FROM disputes WHERE description LIKE '%fraud%' OR description LIKE '%unauthorized%'
            - For unresolved fraud disputes: combine with LEFT JOIN dispute_resolutions to find those without resolutions
            - Always show the actual dispute details in a clear, formatted way
            
            Important response guidelines:
            - Give direct, clear answers without technical jargon
            - If no data found, say "No [specific type] found" instead of "I don't know"
            - Include relevant details like customer ID, amounts, and descriptions when helpful
            - For date-specific queries, mention the actual date range of available data
            - Always format results in a clear, readable way with bullet points or structured text
            """
            
            self.agent = create_sql_agent(
                llm=self.llm,
                toolkit=toolkit,
                agent_type=AgentType.ZERO_SHOT_REACT_DESCRIPTION,
                verbose=True,
                max_iterations=MAX_ITERATIONS,
                handle_parsing_errors=True,  # Changed to boolean for better error handling
                prefix=custom_prefix
            )
            print("✅ SQL Agent initialized successfully")
        except Exception as e:
            raise Exception(f"Failed to setup SQL Agent: {e}")
    
    def query(self, natural_language_query: str) -> Dict[str, Any]:
        """
        Execute natural language query and return structured results.
        """
        try:
            start_time = datetime.now()
            
            # --- NEW: Use the callback handler to capture results ---
            callback = SQLResultCallbackHandler()
            
            # --- COST/PERFORMANCE FIX: Simplified prompt ---
            # The agent's toolkit already provides the schema, so we don't need to.
            # This makes the prompt shorter, cheaper, and faster.
            result = self.agent.invoke(
                {"input": natural_language_query},
                config={"callbacks": [callback]}
            )
            
            end_time = datetime.now()
            execution_time = (end_time - start_time).total_seconds()
            
            agent_output = result.get("output", "")
            
            # --- LOGICAL FIX: Extract and parse the structured data ---
            data_results = self._parse_sql_result(callback.sql_result)
            
            return {
                "success": True,
                "query": natural_language_query,
                "agent_response": agent_output,
                "data": data_results, # Now contains structured data
                "execution_time": execution_time,
                "timestamp": datetime.now().isoformat()
            }
            
        except Exception as e:
            return {
                "success": False, "query": natural_language_query, "error": str(e),
                "agent_response": None, "data": None, "execution_time": 0,
                "timestamp": datetime.now().isoformat()
            }
    
    def query_simple(self, natural_language_query: str) -> str:
        """
        Execute natural language query and return only the agent's response text.
        This is a simplified version for UI display that hides technical details.
        """
        result = self.query(natural_language_query)
        
        if result["success"]:
            response = result["agent_response"]
            # Clean up the response to be more user-friendly
            if response:
                return response.strip()
            else:
                return "No clear answer found for your query."
        else:
            return f"Sorry, I encountered an error: {result.get('error', 'Unknown error')}"
    
    
    def _parse_sql_result(self, sql_result_str: Optional[str]) -> Optional[List[Dict]]:
        """
        NEW: Parses the string representation of SQL results into a list of dictionaries.
        """
        if not sql_result_str:
            return None
        
        try:
            # The tool returns a string like "[('FRAUD', 15), ('OTHERS', 10)]"
            # We can safely evaluate it as a Python literal.
            import ast
            data = ast.literal_eval(sql_result_str)
            
            # If the agent ran a query that returns column names (like from a SELECT *),
            # we would need to fetch those. For now, we assume simple structures
            # or handle them as lists of lists/tuples.
            # A more advanced version would parse the generated SQL to get column names.
            return data
        except (ValueError, SyntaxError, TypeError):
            # If parsing fails, return the raw string as a single-item list
            return [sql_result_str]

    def execute_direct_sql(self, sql_query: str) -> Dict[str, Any]:
        """Execute SQL query directly (for testing/debugging)"""
        try:
            conn = sqlite3.connect(self.db_path)
            df = pd.read_sql_query(sql_query, conn)
            conn.close()
            return {
                "success": True, "sql_query": sql_query, "data": df.to_dict('records'),
                "row_count": len(df), "columns": df.columns.tolist()
            }
        except Exception as e:
            return {"success": False, "sql_query": sql_query, "error": str(e), "data": None}
    
    def get_sample_queries(self) -> List[Dict[str, str]]:
        """Get sample natural language queries for testing"""
        return [
            {"query": "How many disputes were created today?", "description": "Count of disputes by date"},
            {"query": "List all fraud disputes", "description": "Filter disputes by category"},
            {"query": "Show unresolved disputes with amounts over 1000", "description": "Complex filtering"},
            {"query": "Which customer has the most disputes?", "description": "Aggregation and grouping"},
            {"query": "What's the total amount of pending refunds?", "description": "Sum aggregation with filtering"},
            {"query": "Which merchants have more than 2 disputes?", "description": "Join tables and group"}
        ]
    
    def test_connection(self) -> Dict[str, Any]:
        """Test database connection and basic functionality"""
        try:
            test_result = self.execute_direct_sql("SELECT COUNT(*) as total_disputes FROM disputes")
            if test_result["success"]:
                return {
                    "database_connection": "✅ Connected",
                    "total_disputes": test_result["data"][0]["total_disputes"],
                    "openai_connection": "✅ API Key loaded",
                    "agent_status": "✅ Ready"
                }
            else:
                return {"database_connection": "❌ Failed", "error": test_result["error"]}
        except Exception as e:
            return {"database_connection": "❌ Failed", "error": str(e)}


# Utility functions for testing
def test_sql_agent():
    """Test the SQL Agent with sample queries"""
    print("🤖 Testing SQL Agent (v2.0)")
    print("=" * 50)
    
    try:
        agent = SQLAgent()
        connection_test = agent.test_connection()
        print("Connection Test:")
        for key, value in connection_test.items():
            print(f"  {key}: {value}")
        
        if "❌" in str(connection_test):
            print("\n❌ Connection test failed. Please check your setup.")
            return
        
        sample_queries = agent.get_sample_queries()[:3]
        print(f"\n🧪 Testing {len(sample_queries)} sample queries:")
        
        for i, query_info in enumerate(sample_queries, 1):
            query = query_info["query"]
            print(f"\n{i}. Query: '{query}'")
            
            result = agent.query(query)
            
            if result["success"]:
                print(f"   ✅ Success (took {result['execution_time']:.2f}s)")
                print(f"   🗣️ Agent Response: {result['agent_response']}")
                # --- NEW: Print the structured data ---
                print(f"   📊 Structured Data: {result['data']}")
            else:
                print(f"   ❌ Failed: {result['error']}")
        
        print("\n✅ SQL Agent testing completed!")
        
    except Exception as e:
        print(f"\n❌ An error occurred during testing: {e}")
        print("\nPlease ensure:")
        print("1. Your OpenAI API key is correctly set in a .env file.")
        print("2. The database file specified in config/settings.py exists and is populated.")
        print("3. You have run 'pip install -r requirements.txt' to install all packages.")

if __name__ == "__main__":
    test_sql_agent()