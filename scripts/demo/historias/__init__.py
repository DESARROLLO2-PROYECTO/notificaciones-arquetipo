"""Historias de los Sprints 2 a 4 para la demo por criterios."""

from collections.abc import Callable

from scripts.demo.contexto import Contexto
from scripts.demo.historias.callbacks import hu_16
from scripts.demo.historias.condicion import hu_05
from scripts.demo.historias.consulta import hu_07, hu_08
from scripts.demo.historias.destinatarios import hu_13, hu_14
from scripts.demo.historias.entrega import hu_17
from scripts.demo.historias.pedidos import hu_06
from scripts.demo.historias.publicacion import hu_03

# En el orden en que se cuentan: reportar, publicar, configurar, entregar y consultar.
SPRINT: dict[str, tuple[str, Callable[[Contexto], None]]] = {
    "05": ("HU-NOT-05", hu_05),
    "06": ("HU-NOT-06", hu_06),
    "03": ("HU-NOT-03", hu_03),
    "13": ("HU-NOT-13", hu_13),
    "14": ("HU-NOT-14", hu_14),
    "16": ("HU-NOT-16", hu_16),
    "17": ("HU-NOT-17", hu_17),
    "07": ("HU-NOT-07", hu_07),
    "08": ("HU-NOT-08", hu_08),
}
