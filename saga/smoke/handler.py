"""Lambda de humo de la saga (E3): deja el task token en su log para que alguien lo reanude.

Solo prueba el patrón de callback (waitForTaskToken). Se elimina cuando existan las máquinas
reales de vendedor y comprador.
"""

import json


def handler(event, context):
    entrada = event.get("input") or {}
    print(
        json.dumps(
            {
                "evento": "saga-smoke",
                "nombre": entrada.get("nombre"),
                "taskToken": event["taskToken"],
            }
        )
    )
    return {}
