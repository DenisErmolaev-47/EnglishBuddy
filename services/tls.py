import hashlib
import ssl
from functools import lru_cache
from urllib.request import urlopen

import certifi

ROOT_URL = "https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt"
FINGERPRINT = "d26d2d0231b7c39f92cc738512ba54103519e4405d68b5bd703e9788ca8ecf31"


@lru_cache(maxsize=1)
def giga_ssl():
    context = ssl.create_default_context(cafile=certifi.where())
    with urlopen(ROOT_URL, context=context, timeout=10) as response:
        certificate = response.read(16384).decode("ascii")
    der = ssl.PEM_cert_to_DER_cert(certificate)
    if hashlib.sha256(der).hexdigest() != FINGERPRINT:
        raise ValueError("Не совпадает отпечаток сертификата")
    context.load_verify_locations(cadata=certificate)
    return context
