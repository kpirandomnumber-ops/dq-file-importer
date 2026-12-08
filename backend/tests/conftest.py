import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture()
def settings(tmp_path):
    s = Settings(data_dir=tmp_path / "data", import_dir=tmp_path / "import",
                 frontend_dist=tmp_path / "nodist")
    (tmp_path / "import").mkdir()
    s.ensure_dirs()
    return s


@pytest.fixture()
def client(settings):
    app = create_app(settings)
    with TestClient(app) as c:
        c.services = app.state.services
        yield c


SAMPLE = """id;name;plz;betrag;datum;aktiv
1;Anna;10115;12,50;01.02.2024;ja
2;Bernd;80331;13,00;02.02.2024;nein
3; Carla;1234;11,75;03.02.2024;ja
4;;20095;12,10;2024-02-04;ja
5;Dora;50667;9999;05.02.2024;nein
6;Emil;60311;abc;06.02.2024;ja
7;Frida;70173;12,30;07.02.2024;ja
8;Gert;01067;12,20;08.02.2024;nein
9;Hans;04109;12,40;09.02.2024;ja
10;Ida;90402;12,60;kein datum;ja
"""
