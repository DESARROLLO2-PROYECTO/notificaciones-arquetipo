"""Un stack aparte para la demo, que se crea al empezar y se borra al terminar.

Es otro proyecto de Docker Compose, con sus volúmenes y sus puertos, configurado con
`.env.example`. Lo que ya haya en la máquina (el `docker compose` propio, su base, sus colas, sus
llaves, el `.env` y `.demo.env`) no se lee ni se modifica.
"""

import os
import subprocess
from collections.abc import Callable, MutableMapping
from pathlib import Path
from types import TracebackType

from scripts.demo.configuracion import preparar_llaves
from scripts.demo.entorno import DockerLocal

PROYECTO = "notif-demo"
PUERTO_API = 8190
PUERTO_RABBITMQ = 5772
ARCHIVO_LLAVES = Path(".demo-aislado.env")
URL = f"http://localhost:{PUERTO_API}"


def variables() -> dict[str, str]:
    """Con esto, cualquier `docker compose` apunta al stack de la demo y no al propio."""
    return {
        "COMPOSE_PROJECT_NAME": PROYECTO,
        "COMPOSE_FILE": os.pathsep.join(["docker-compose.yml", "scripts/demo/compose.aislado.yml"]),
        "COMPOSE_ENV_FILES": ".env.example",
        "API_PORT": str(PUERTO_API),
        "RABBITMQ_PORT": str(PUERTO_RABBITMQ),
    }


class StackAislado:
    def __init__(
        self,
        raiz: Path,
        correr: Callable[..., "subprocess.CompletedProcess[str]"] = subprocess.run,
        entorno: MutableMapping[str, str] | None = None,
    ) -> None:
        self._raiz = raiz
        self._correr = correr
        self._entorno = os.environ if entorno is None else entorno
        self._anterior: dict[str, str | None] = {}
        self.archivo = raiz / ARCHIVO_LLAVES

    def __enter__(self) -> "StackAislado":
        for nombre, valor in variables().items():
            self._anterior[nombre] = self._entorno.get(nombre)
            self._entorno[nombre] = valor
        return self

    def __exit__(
        self,
        tipo: type[BaseException] | None,
        error: BaseException | None,
        traza: TracebackType | None,
    ) -> None:
        for nombre, valor in self._anterior.items():
            if valor is None:
                self._entorno.pop(nombre, None)
            else:
                self._entorno[nombre] = valor

    def _compose(self, *args: str) -> str | None:
        """Devuelve None si salió bien, o las últimas líneas del error."""
        try:
            r = self._correr(
                ["docker", "compose", *args],
                cwd=self._raiz, capture_output=True, text=True, check=False,
            )  # fmt: skip
        except OSError as error:
            return str(error)
        if r.returncode == 0:
            return None
        return "\n".join((r.stderr or r.stdout).strip().splitlines()[-8:])

    def levantar(self) -> str | None:
        # El worker se construye ya, pero solo lo arranca la historia que lo necesita.
        return self._compose("--profile", "worker", "build") or self._compose("up", "-d", "--wait")

    def crear_llaves(self) -> None:
        """Llaves nuevas en cada ejecución: si el stack se mantuvo, se borran las anteriores."""
        DockerLocal(self._raiz).sql("delete from api_keys")
        preparar_llaves(self._raiz, self.archivo)

    def bajar(self) -> str | None:
        """Borra contenedores, volúmenes, imágenes propias y el archivo de llaves."""
        error = self._compose(
            "--profile", "worker", "--profile", "planificador",
            "down", "-v", "--remove-orphans", "--rmi", "local",
        )  # fmt: skip
        self.archivo.unlink(missing_ok=True)
        return error
