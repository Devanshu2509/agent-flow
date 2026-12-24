from agents.tools.create_ticket import create_ticket
from agents.tools.send_email import send_email
from engine.tools import Toolbox
from engine.workflow import Registry
from workflows.ticket_intake import ticket_intake
from workflows.tools import lookup_customer

registry = Registry(ticket_intake)
tools = Toolbox(lookup_customer, create_ticket, send_email)
