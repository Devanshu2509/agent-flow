from agents.tools.create_ticket import create_ticket
from agents.tools.http_get import http_get
from agents.tools.search_docs import search_docs
from agents.tools.send_email import send_email
from agents.tools.sql_query import sql_query
from engine.tools import Toolbox
from engine.workflow import Registry
from workflows.support_triage import support_triage
from workflows.ticket_intake import ticket_intake
from workflows.tools import lookup_customer

registry = Registry(ticket_intake, support_triage)
tools = Toolbox(lookup_customer, create_ticket, send_email, search_docs, http_get, sql_query)
