from engine.workflow import Registry, Tool
from workflows.ticket_intake import ticket_intake
from workflows.tools import assign_queue, lookup_customer

registry = Registry(ticket_intake)

tools: dict[str, Tool] = {
    "lookup_customer": lookup_customer,
    "assign_queue": assign_queue,
}
