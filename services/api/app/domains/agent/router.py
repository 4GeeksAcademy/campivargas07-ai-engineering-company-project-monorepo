"""Authenticated FastAPI endpoint for the LangGraph support agent (Part 1 + MEM-092 memory)."""
import asyncio
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session

from app.database import get_db
from app.domains.access.policy import access_context
from app.domains.agent.graph import InvalidQuestionError, execute_agent_query
from app.domains.agent.memory import MemoryPolicy
from app.domains.agent.mcp_client import query_incidents_via_mcp
from app.domains.auth.dependencies import get_current_user, oauth2_scheme
from data.process.config import ConfigurationError, ProviderError, RagError

router = APIRouter(
    prefix="/agent",
    tags=["agent"],
    dependencies=[Depends(get_current_user)],
)


class AgentQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=128)
    client_request_id: str | None = Field(default=None, max_length=128)


class AgentQueryResponse(BaseModel):
    answer: str
    conversation_id: str | None = None
    run_id: str | None = None
    route: str | None = None
    memory_proposal: dict | None = None


@router.post("/query", response_model=AgentQueryResponse, response_model_exclude_none=True)
async def query_agent(
    body: AgentQueryRequest,
    current_user: dict = Depends(get_current_user),
    token: str = Depends(oauth2_scheme),
    session: Session = Depends(get_db),
) -> AgentQueryResponse:
    context = access_context(current_user)
    conversation_id = body.conversation_id or f"conv-{uuid4().hex[:12]}"
    scoped_id = f"{context.user_uuid}.{context.department_id}.{context.role_id}.{context.rank}.{conversation_id}"
    try:
        result = await asyncio.to_thread(
            execute_agent_query,
            body.question,
            thread_id=scoped_id,
            conversation_id=scoped_id,
            user_uuid=current_user.get("uuid"),
            memory_policy=MemoryPolicy.from_env(),
            incident_fn=lambda query: query_incidents_via_mcp(query, delegated_token=token),
        )
        session.expire_all()
        refreshed_user = await get_current_user(token, session)
        if access_context(refreshed_user) != context:
            raise HTTPException(403, "La asignación del usuario cambió durante la consulta.")
        return AgentQueryResponse(
            answer=result["answer"],
            conversation_id=conversation_id if result.get("conversation_id") else None,
            run_id=result.get("run_id"),
            route=result.get("route"),
            memory_proposal=result.get("memory_proposal"),
        )
    except InvalidQuestionError:
        raise HTTPException(422, "La pregunta no puede estar vacía.") from None
    except ConfigurationError:
        raise HTTPException(503, "La base de conocimiento aún no está configurada.") from None
    except ProviderError:
        raise HTTPException(502, "No se pudo generar la respuesta. Inténtalo de nuevo.") from None
    except RagError:
        raise HTTPException(503, "La base de conocimiento no está disponible. Inténtalo de nuevo.") from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(500, "Error interno al procesar la consulta del agente.") from None
