"""
LangGraph Multi-Agent Orchestration Workflow
"""

import os
import sys
from typing import Dict, List, Any, Optional, Literal
from datetime import datetime
import json
import uuid
from dataclasses import asdict

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langgraph.graph import StateGraph, END
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, Field
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.pydantic_v1 import BaseModel as V1BaseModel, Field as V1Field

# LangSmith integration
from langsmith import traceable
import langsmith

from models.dispute_classifier import DisputeClassifier, ClassificationResult
from models.resolution_engine import ResolutionEngine, ResolutionSuggestion
from agents.sql_agent import SQLAgent

load_dotenv()

if os.getenv("LANGSMITH_API_KEY"):
    os.environ["LANGCHAIN_TRACING_V2"] = "true"
    os.environ["LANGCHAIN_PROJECT"] = "fintech-dispute-assistant"
    print("✅ LangSmith tracing enabled")
else:
    print("⚠️ LangSmith API key not found - tracing disabled")


# --- NEW: Pydantic model for the LLM-based router ---
class RouteQuery(V1BaseModel):
    """Routes the user's query to the appropriate tool."""
    intent: Literal["classify", "query", "fallback"] = V1Field(
        ...,
        description="Given the user query, route it to the most appropriate tool: 'classify' for dispute descriptions, 'query' for analytics questions, or 'fallback' for ambiguous requests."
    )

# --- DATA INTEGRITY FIX: Store objects directly, not dicts ---
class WorkflowState(BaseModel):
    """State model for the LangGraph workflow"""
    class Config:
        arbitrary_types_allowed = True # Allow storing custom objects like ClassificationResult

    user_input: str
    intent: Optional[str] = None
    
    # Store the actual objects to prevent data loss
    classification_result: Optional[ClassificationResult] = None
    resolution_result: Optional[ResolutionSuggestion] = None
    sql_result: Optional[Dict] = None
    
    # Contextual info for classification
    customer_id: Optional[str] = None
    amount: Optional[float] = None
    
    # Conversation memory
    session_id: Optional[str] = None
    conversation_history: List[Dict[str, str]] = Field(default_factory=list)
    
    final_response: Optional[str] = None
    error_message: Optional[str] = None
    workflow_path: List[str] = Field(default_factory=list)
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat())


class ConversationMemory:
    """Manages conversation history and context for chat sessions"""
    
    def __init__(self, max_history: int = 10):
        self.max_history = max_history
        self.sessions: Dict[str, List[Dict[str, str]]] = {}
    
    def add_exchange(self, session_id: str, user_input: str, assistant_response: str):
        """Add a user-assistant exchange to the conversation history"""
        if session_id not in self.sessions:
            self.sessions[session_id] = []
        
        # Add the exchange
        self.sessions[session_id].append({
            "role": "user",
            "content": user_input,
            "timestamp": datetime.now().isoformat()
        })
        self.sessions[session_id].append({
            "role": "assistant", 
            "content": assistant_response,
            "timestamp": datetime.now().isoformat()
        })
        
        # Keep only the last max_history exchanges (user + assistant pairs)
        if len(self.sessions[session_id]) > self.max_history * 2:
            self.sessions[session_id] = self.sessions[session_id][-(self.max_history * 2):]
    
    def get_conversation_context(self, session_id: str) -> str:
        """Get formatted conversation context for LLM understanding"""
        if session_id not in self.sessions or not self.sessions[session_id]:
            return ""
        
        context_lines = []
        for msg in self.sessions[session_id][-6:]:  # Last 3 exchanges
            role = "User" if msg["role"] == "user" else "Assistant"
            context_lines.append(f"{role}: {msg['content']}")
        
        return "\n".join(context_lines)
    
    def get_session_history(self, session_id: str) -> List[Dict[str, str]]:
        """Get full conversation history for a session"""
        return self.sessions.get(session_id, [])
    
    def clear_session(self, session_id: str):
        """Clear conversation history for a session"""
        if session_id in self.sessions:
            del self.sessions[session_id]


class DisputeAssistantWorkflow:
    """Main workflow orchestrator using LangGraph"""
    
    def __init__(self):
        self.classifier = DisputeClassifier()
        self.resolution_engine = ResolutionEngine()
        self.sql_agent = None
        self.conversation_memory = ConversationMemory(max_history=5)  # Store last 5 exchanges
        
        if os.getenv("OPENAI_API_KEY"):
            try:
                self.sql_agent = SQLAgent()
                # --- NEW: LLM-based router for intelligent routing ---
                self.router_llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)
                self.structured_router = self.router_llm.with_structured_output(RouteQuery)
                print("✅ SQL Agent and LLM Router initialized successfully")
            except Exception as e:
                print(f"⚠️ LLM components initialization failed: {e}")
        else:
            print("⚠️ OpenAI API key not found. SQL Agent and LLM Router disabled.")
            
        self.workflow = self._build_workflow()
        print("✅ Dispute Assistant Workflow initialized")
    
    def _build_workflow(self) -> CompiledStateGraph:
        workflow = StateGraph(WorkflowState)
        
        workflow.add_node("router", self._router_node)
        workflow.add_node("classifier", self._classifier_node)
        workflow.add_node("resolution", self._resolution_node)
        workflow.add_node("sql_agent", self._sql_agent_node)
        workflow.add_node("fallback", self._fallback_node)
        workflow.add_node("response_formatter", self._response_formatter_node)
        workflow.add_node("error_handler", self._error_handler_node)
        
        workflow.set_entry_point("router")
        
        workflow.add_conditional_edges("router", self._router_condition)
        
        # --- ROBUST ERROR HANDLING: Route to error handler on failure ---
        workflow.add_conditional_edges("classifier", self._check_for_errors, {"continue": "resolution", "error": "error_handler"})
        workflow.add_conditional_edges("resolution", self._check_for_errors, {"continue": "response_formatter", "error": "error_handler"})
        workflow.add_conditional_edges("sql_agent", self._check_for_errors, {"continue": "response_formatter", "error": "error_handler"})
        
        workflow.add_edge("fallback", "response_formatter")
        workflow.add_edge("response_formatter", END)
        workflow.add_edge("error_handler", END) # End the workflow after handling an error
        
        return workflow.compile()
    
    @traceable(name="dispute_router")
    def _router_node(self, state: WorkflowState) -> WorkflowState:
        """Router node - uses an LLM to determine which path to take."""
        state.workflow_path.append("router")
        
        # Get conversation context if session_id is provided
        conversation_context = ""
        if state.session_id:
            conversation_context = self.conversation_memory.get_conversation_context(state.session_id)
        
        if not self.sql_agent or not self.structured_router:
            # Fallback to keyword routing if LLM is not available
            user_input = state.user_input.lower()
            if any(k in user_input for k in ["dispute", "charged twice", "fraud", "failed", "refund"]):
                state.intent = "classify"
            else:
                state.intent = "fallback" # Default to fallback if unsure
            return state

        # --- SMARTER ROUTING: Use LLM for intent detection with conversation context ---
        try:
            query_with_context = f"User query: '{state.user_input}'"
            if conversation_context:
                query_with_context += f"\n\nRecent conversation context:\n{conversation_context}"
            
            route = self.structured_router.invoke(query_with_context)
            state.intent = route.intent
        except Exception as e:
            print(f"Router LLM failed: {e}. Defaulting to fallback.")
            state.intent = "fallback"
            
        return state
    
    def _router_condition(self, state: WorkflowState) -> Literal["classifier", "sql_agent", "fallback"]:
        """Conditional edge function for router."""
        return {"classify": "classifier", "query": "sql_agent"}.get(state.intent, "fallback")

    def _check_for_errors(self, state: WorkflowState) -> Literal["continue", "error"]:
        """Check if the previous node set an error message."""
        return "error" if state.error_message else "continue"

    @traceable(name="dispute_classifier")
    def _classifier_node(self, state: WorkflowState) -> WorkflowState:
        state.workflow_path.append("classifier")
        try:
            result = self.classifier.classify_single_text(
                description=state.user_input,
                customer_id=state.customer_id,
                amount=state.amount
            )
            # --- DATA INTEGRITY FIX: Store the whole object ---
            state.classification_result = result
        except Exception as e:
            state.error_message = f"Classification error: {str(e)}"
        return state
    
    @traceable(name="resolution_engine")
    def _resolution_node(self, state: WorkflowState) -> WorkflowState:
        state.workflow_path.append("resolution")
        try:
            # No need to reconstruct the object, just use it directly
            resolution = self.resolution_engine.suggest_resolution(state.classification_result)
            state.resolution_result = resolution
        except Exception as e:
            state.error_message = f"Resolution error: {str(e)}"
        return state
    
    @traceable(name="sql_agent")
    def _sql_agent_node(self, state: WorkflowState) -> WorkflowState:
        state.workflow_path.append("sql_agent")
        try:
            # Enhance query with conversation context for follow-ups
            query = state.user_input
            if state.session_id:
                conversation_context = self.conversation_memory.get_conversation_context(state.session_id)
                if conversation_context and any(word in state.user_input.lower() for word in ["that", "those", "them", "it", "more", "details", "show me"]):
                    query = f"{state.user_input}\n\nContext from recent conversation:\n{conversation_context}"
            
            result = self.sql_agent.query(query)
            state.sql_result = result
            if not result.get("success"):
                state.error_message = result.get("error", "SQL Agent failed without a specific error.")
        except Exception as e:
            state.error_message = f"SQL Agent execution error: {str(e)}"
        return state

    @traceable(name="error_handler")
    def _error_handler_node(self, state: WorkflowState) -> WorkflowState:
        """A dedicated node to handle and format errors gracefully."""
        state.workflow_path.append("error_handler")
        state.final_response = f"❌ An error occurred during the '{state.workflow_path[-2]}' step: {state.error_message}"
        return state

    @traceable(name="fallback_handler")
    def _fallback_node(self, state: WorkflowState) -> WorkflowState:
        state.workflow_path.append("fallback")
        state.final_response = "I'm not sure how to help with that. You can either describe a transaction dispute for classification or ask an analytical question about the dispute data (e.g., 'How many fraud disputes are there?')."
        return state
    
    @traceable(name="response_formatter")
    def _response_formatter_node(self, state: WorkflowState) -> WorkflowState:
        state.workflow_path.append("response_formatter")
        
        if state.resolution_result:
            classification = state.classification_result
            resolution = state.resolution_result
            state.final_response = (
                f"🔍 **Dispute Classification Result**\n"
                f"**Category**: {classification.predicted_category}\n"
                f"**Confidence**: {classification.confidence:.2f}\n"
                f"**Explanation**: {classification.explanation}\n\n"
                f"🛠️ **Resolution Suggestion**\n"
                f"**Action**: {resolution.suggested_action}\n"
                f"**Priority**: {resolution.priority}\n"
                f"**Justification**: {resolution.justification}"
            )
        elif state.sql_result:
            sql_result = state.sql_result
            # Only show the agent's response, not the query or raw data
            agent_response = sql_result.get('agent_response', '').strip()
            
            # Clean response - remove technical jargon and make it conversational
            if agent_response:
                state.final_response = agent_response
            else:
                state.final_response = "No clear answer found for your query."
        elif not state.final_response:
            state.final_response = "An unexpected issue occurred, and no response was generated."
        return state
    
    @traceable(name="dispute_workflow")
    def process_user_input(self, user_input: str, customer_id: str = None, amount: float = None, session_id: str = None) -> Dict[str, Any]:
        """Main entry point - process user input through the workflow."""
        try:
            initial_state = WorkflowState(
                user_input=user_input, 
                customer_id=customer_id, 
                amount=amount,
                session_id=session_id
            )
            
            final_state_dict = self.workflow.invoke(initial_state)
            
            if final_state_dict.get("classification_result"):
                final_state_dict["classification_result"] = asdict(final_state_dict["classification_result"])
            
            if final_state_dict.get("resolution_result"):
                final_state_dict["resolution_result"] = asdict(final_state_dict["resolution_result"])

            final_state_dict["success"] = not final_state_dict.get("error_message")
            final_state_dict["response"] = final_state_dict.get("final_response")
            
            # Store conversation in memory if session_id provided
            if session_id and final_state_dict.get("response"):
                self.conversation_memory.add_exchange(
                    session_id=session_id,
                    user_input=user_input,
                    assistant_response=final_state_dict["response"]
                )

            return final_state_dict

        except Exception as e:
            return {"success": False, "response": f"Workflow invocation error: {str(e)}", "error": str(e)}
    
    def get_conversation_history(self, session_id: str) -> List[Dict[str, str]]:
        """Get conversation history for a session"""
        return self.conversation_memory.get_session_history(session_id)
    
    def clear_conversation_history(self, session_id: str):
        """Clear conversation history for a session"""
        self.conversation_memory.clear_session(session_id)
    
    def get_workflow_visualization(self) -> str:
        """Get a text representation of the workflow"""
        return """
🔄 **Dispute Assistant Workflow**

┌─────────────┐
│   Router    │ ← Entry Point
└─────┬───────┘
      │
      ├─── Classify Intent ──→ ┌─────────────┐    ┌──────────────┐    ┌─────────────────┐
      │                        │ Classifier  │───→│ Resolution   │───→│ Response        │
      │                        └─────────────┘    │ Engine       │    │ Formatter       │
      │                                           └──────────────┘    │                 │
      ├─── Query Intent ────→ ┌─────────────┐                        │                 │
      │                       │ SQL Agent   │───────────────────────→│                 │
      │                       └─────────────┘                        │                 │
      │                                                               │                 │
      └─── Fallback ───────→ ┌─────────────┐                        │                 │
                              │ Fallback    │───────────────────────→│                 │
                              └─────────────┘                        └─────────────────┘
                                                                              │
                                                                              ▼
                                                                            END

**Workflow Components:**
1. **Router**: Determines intent (classify, query, fallback)
2. **Classifier**: Categorizes disputes using AI + fuzzy matching
3. **Resolution Engine**: Suggests actions based on classification
4. **SQL Agent**: Handles natural language analytics queries
5. **Fallback**: Provides help when intent is unclear
6. **Response Formatter**: Creates user-friendly output
"""


# Testing function
def test_workflow():
    """Test the complete workflow"""
    print("🔄 Testing Dispute Assistant Workflow")
    print("=" * 60)
    
    try:
        # Initialize workflow
        workflow = DisputeAssistantWorkflow()
        
        # Test cases
        test_cases = [
            {
                "input": "I got charged twice for the same UPI payment",
                "type": "Classification"
            },
            {
                "input": "How many fraud disputes are there today?",
                "type": "SQL Query"
            },
            {
                "input": "Help me with something",
                "type": "Fallback"
            }
        ]
        
        for i, test_case in enumerate(test_cases, 1):
            print(f"\n{i}. Testing {test_case['type']}")
            print(f"Input: {test_case['input']}")
            print("-" * 40)
            
            result = workflow.process_user_input(test_case['input'])
            
            if result["success"]:
                print(f"Intent: {result['intent']}")
                print(f"Path: {' → '.join(result['workflow_path'])}")
                print(f"Response: {result['response'][:200]}...")
            else:
                print(f"❌ Error: {result['error']}")
        
        # Show workflow visualization
        print(f"\n{workflow.get_workflow_visualization()}")
        print("✅ Workflow testing completed!")
        
    except Exception as e:
        print(f"❌ Error testing workflow: {e}")


if __name__ == "__main__":
    # A simple test function
    workflow = DisputeAssistantWorkflow()
    print("\n--- Testing Classification ---")
    result = workflow.process_user_input("I was charged twice for my coffee order")
    print(result.get('final_response'))
    
    if workflow.sql_agent:
        print("\n--- Testing SQL Query ---")
        result = workflow.process_user_input("how many fraud disputes are there?")
        print(result.get('final_response'))
    
    print("\n--- Testing Fallback ---")
    result = workflow.process_user_input("what is the weather today?")
    print(result.get('final_response'))