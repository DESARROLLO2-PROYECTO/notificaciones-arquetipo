"""El stack aparte de la demo: no toca lo local y se borra pase lo que pase."""

import subprocess
from pathlib import Path

import pytest

from scripts.demo import aislado, criterios
from scripts.demo.aislado import PROYECTO, StackAislado


class Docker:
    """Registra los comandos; puede hacer fallar el que contenga una palabra."""

    def __init__(self, falla=""):
        self.comandos = []
        self.falla = falla

    def __call__(self, comando, **_):
        self.comandos.append(" ".join(comando))
        mal = bool(self.falla) and self.falla in comando
        return subprocess.CompletedProcess(comando, int(mal), "", "no hay puerto" if mal else "")


def test_apunta_compose_a_otro_proyecto_y_restaura_las_variables(tmp_path):
    entorno = {"API_PORT": "8090"}

    with StackAislado(tmp_path, Docker(), entorno):
        assert entorno["COMPOSE_PROJECT_NAME"] == PROYECTO
        assert entorno["COMPOSE_ENV_FILES"] == ".env.example"
        assert entorno["API_PORT"] == "8190"

    assert entorno == {"API_PORT": "8090"}


def test_el_override_deja_de_leer_el_env_en_todos_los_servicios_que_lo_usan():
    base = Path("docker-compose.yml").read_text()
    override = Path("scripts/demo/compose.aislado.yml").read_text()

    assert base.count("env_file: .env") == override.count("env_file: !override [.env.example]")


def test_bajar_borra_volumenes_y_el_archivo_de_llaves(tmp_path):
    docker = Docker()
    stack = StackAislado(tmp_path, docker, {})
    stack.archivo.write_text("DEMO_LLAVE_ADMIN=x\n")

    assert stack.bajar() is None

    assert "down -v --remove-orphans --rmi local" in docker.comandos[0]
    assert not stack.archivo.exists()


def test_levantar_construye_y_espera_o_devuelve_el_error(tmp_path):
    bien, mal = Docker(), Docker(falla="up")

    assert StackAislado(tmp_path, bien, {}).levantar() is None
    assert StackAislado(tmp_path, mal, {}).levantar() == "no hay puerto"
    assert bien.comandos == ["docker compose --profile worker build", "docker compose up -d --wait"]


def test_sin_docker_devuelve_el_motivo(tmp_path):
    def sin_docker(*_, **__):
        raise OSError("docker no está instalado")

    assert "docker" in StackAislado(tmp_path, sin_docker, {}).levantar()


class StackFalso(StackAislado):
    """Un stack que no llama a Docker."""

    def __init__(self, raiz, pasos, error=None, llaves=None):
        super().__init__(raiz, Docker(), {})
        self.pasos, self._error, self._llaves = pasos, error, llaves

    def levantar(self):
        self.pasos.append("levantar")
        return self._error

    def crear_llaves(self):
        self.pasos.append("llaves")
        if self._llaves:
            raise self._llaves
        self.archivo.write_text("DEMO_LLAVE_INVENTARIO=" + "a" * 43 + "\n")

    def bajar(self):
        self.pasos.append("bajar")
        return None


def _main(tmp_path, monkeypatch, argv, ejecutar=lambda *a: 0, **stack):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(criterios, "_ejecutar", ejecutar)
    pasos, salida = [], []
    codigo = criterios.main(
        argv, escribir=salida.append, crear_stack=lambda raiz: StackFalso(raiz, pasos, **stack)
    )
    return codigo, pasos, "\n".join(salida)


def test_por_defecto_levanta_corre_con_datos_propios_y_borra(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_URL", "https://produccion.example.com")
    monkeypatch.setenv("DEMO_LLAVE_INVENTARIO", "llave-de-la-terminal")
    visto = {}

    def ejecutar(args, config, *_):
        visto.update(url=config.url, llave=config.llaves["inventario"], vaciar=args.vaciar)
        return 0

    codigo, pasos, salida = _main(tmp_path, monkeypatch, ["--hu", "05"], ejecutar)

    assert codigo == 0 and pasos == ["levantar", "llaves", "bajar"]
    assert visto == {"url": aislado.URL, "llave": "a" * 43, "vaciar": True}
    assert "lo suyo quedó como estaba" in salida


def test_borra_el_stack_aunque_se_interrumpa(tmp_path, monkeypatch):
    def interrumpir(*_):
        raise KeyboardInterrupt

    pasos: list[str] = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(criterios, "_ejecutar", interrumpir)

    with pytest.raises(KeyboardInterrupt):
        criterios.main(
            ["--hu", "05"],
            escribir=lambda _: None,
            crear_stack=lambda raiz: StackFalso(raiz, pasos),
        )

    assert pasos[-1] == "bajar"


@pytest.mark.parametrize(
    "falla", [{"error": "puerto ocupado"}, {"llaves": RuntimeError("sin llaves")}]
)
def test_si_no_arranca_avisa_y_limpia(tmp_path, monkeypatch, falla):
    codigo, pasos, salida = _main(tmp_path, monkeypatch, ["--hu", "05"], **falla)

    assert codigo == criterios.SIN_EJECUTAR and pasos[-1] == "bajar"
    assert "✗" in salida


def test_mantener_no_borra_y_bajar_borra(tmp_path, monkeypatch):
    _, pasos, salida = _main(tmp_path, monkeypatch, ["--hu", "05", "--mantener"])
    assert "bajar" not in pasos and "--bajar" in salida

    codigo, pasos, _ = _main(tmp_path, monkeypatch, ["--bajar"])
    assert codigo == 0 and pasos == ["bajar"]


def test_en_mi_stack_no_crea_otro(tmp_path, monkeypatch):
    _, pasos, _ = _main(tmp_path, monkeypatch, ["--hu", "05", "--en-mi-stack"])

    assert pasos == []


def test_sin_historia_ni_bajar_es_un_error(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        _main(tmp_path, monkeypatch, [])
