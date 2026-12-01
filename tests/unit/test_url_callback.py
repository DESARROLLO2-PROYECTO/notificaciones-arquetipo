import pytest

from app.domain.errores import UrlCallbackInvalida
from app.domain.url_callback import LARGO_MAXIMO, validar_url_callback

PUBLICA = "93.184.216.34"


class Resolutor:
    def __init__(self, direcciones=(PUBLICA,), falla=None):
        self.direcciones = list(direcciones)
        self.falla = falla
        self.consultas = []

    def resolver(self, nombre):
        self.consultas.append(nombre)
        if self.falla:
            raise self.falla
        return self.direcciones


@pytest.mark.parametrize(
    "url",
    [
        "https://equipo.example.com/notificaciones",
        "HTTPS://Equipo.Example.com/hook?token=1#parte",
        "https://equipo.example.com:8443/hook",
        "https://equipo.example.com./hook",
        "https://8.8.8.8/hook",
        "https://[2001:4860:4860::8888]/hook",
        "https://" + "a" * 20 + ".example.com/" + "p" * (LARGO_MAXIMO - 45),
    ],
)
def test_acepta_direcciones_https_publicas(url):
    resolutor = Resolutor()

    validar_url_callback(url, resolutor)  # no lanza


def test_resuelve_el_nombre_en_minuscula_y_sin_punto_final():
    resolutor = Resolutor()

    validar_url_callback("https://Equipo.Example.com./hook", resolutor)

    assert resolutor.consultas == ["equipo.example.com"]


def test_una_direccion_ip_no_consulta_dns():
    resolutor = Resolutor()

    validar_url_callback("https://8.8.8.8/hook", resolutor)

    assert resolutor.consultas == []


@pytest.mark.parametrize(
    ("url", "motivo"),
    [
        ("", "vacía"),
        ("https://equipo.example.com/ hook", "espacios"),
        ("https://equipo.example.com/\nhook", "espacios"),
        ("http://equipo.example.com/hook", "https"),
        ("ftp://equipo.example.com/hook", "https"),
        ("equipo.example.com/hook", "https"),
        ("//equipo.example.com/hook", "https"),
        ("https://", "nombre del servidor"),
        ("https:///hook", "nombre del servidor"),
        ("https://usuario:clave@equipo.example.com/hook", "usuario"),
        ("https://usuario@equipo.example.com/hook", "usuario"),
        ("https://equipo.example.com:99999/hook", "formato"),
        ("https://equipo.example.com:abc/hook", "formato"),
        ("https://localhost/hook", "localhost"),
        ("https://LOCALHOST:8443/hook", "localhost"),
        ("https://api.localhost/hook", "localhost"),
        ("https://localhost./hook", "localhost"),
        ("https://" + "a" * LARGO_MAXIMO + ".com/", "2048"),
    ],
)
def test_rechaza_urls_que_no_son_https_o_estan_mal_formadas(url, motivo):
    with pytest.raises(UrlCallbackInvalida) as error:
        validar_url_callback(url, Resolutor())

    assert motivo in error.value.motivo
    assert error.value.mensaje == (
        "La URL del callback no es válida: debe ser una dirección https pública"
    )


@pytest.mark.parametrize(
    "direccion",
    [
        "127.0.0.1",
        "127.1.2.3",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",  # metadatos de la nube
        "100.64.0.1",  # CGNAT
        "0.0.0.0",
        "224.0.0.1",
        "239.255.255.250",
        "255.255.255.255",
        "ff02::1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
    ],
)
def test_rechaza_ip_literales_no_publicas(direccion):
    host = f"[{direccion}]" if ":" in direccion else direccion

    with pytest.raises(UrlCallbackInvalida) as error:
        validar_url_callback(f"https://{host}/hook", Resolutor())

    assert "pública" in error.value.motivo


@pytest.mark.parametrize("direccion", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1"])
def test_rechaza_un_nombre_que_resuelve_a_una_direccion_privada(direccion):
    with pytest.raises(UrlCallbackInvalida) as error:
        validar_url_callback("https://interno.example.com/hook", Resolutor([direccion]))

    assert "pública" in error.value.motivo


def test_rechaza_si_alguna_de_las_direcciones_es_privada():
    resolutor = Resolutor([PUBLICA, "10.0.0.8"])

    with pytest.raises(UrlCallbackInvalida):
        validar_url_callback("https://mixto.example.com/hook", resolutor)


def test_rechaza_un_nombre_que_no_resuelve():
    for falla in (OSError("no hay"), ValueError("etiqueta inválida")):
        with pytest.raises(UrlCallbackInvalida) as error:
            validar_url_callback("https://no-existe.example.com/hook", Resolutor(falla=falla))

        assert "no resuelve" in error.value.motivo


def test_rechaza_un_nombre_sin_direcciones():
    with pytest.raises(UrlCallbackInvalida):
        validar_url_callback("https://vacio.example.com/hook", Resolutor([]))


def test_rechaza_las_formas_numericas_que_el_sistema_traduce_a_loopback():
    # inet_aton acepta "2130706433" y "0x7f.1" como 127.0.0.1: el resolutor las devuelve así
    for host in ("2130706433", "0x7f.1"):
        with pytest.raises(UrlCallbackInvalida):
            validar_url_callback(f"https://{host}/hook", Resolutor(["127.0.0.1"]))


@pytest.mark.parametrize("devuelto", ["no-es-una-ip", "", "999.1.1.1"])
def test_rechaza_un_resolutor_que_devuelve_algo_que_no_es_una_direccion(devuelto):
    with pytest.raises(UrlCallbackInvalida) as error:
        validar_url_callback("https://raro.example.com/hook", Resolutor([devuelto]))

    assert "pública" in error.value.motivo


def test_acepta_una_direccion_ipv6_publica_con_identificador_de_zona():
    validar_url_callback("https://raro.example.com/hook", Resolutor(["2001:4860:4860::8888%eth0"]))
