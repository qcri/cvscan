"""Generate the benchmark's extra CVs in `benchmarks/cvs/`: harder layouts than `samples/`.

Each candidate is written once, by hand, as the `ExtractedCV` a careful reader would produce from
the page -- that is the reference -- and then rendered to a PDF in its own layout. Everything the
benchmark scores (names, contact, institutions, degree levels, years, employers, titles, dates,
skills) is printed on the page exactly as the reference has it, and nothing is in the reference
that the page does not show. Judgement fields (seniority, discipline, sector) are the most
defensible reading and are reported, not used as pass/fail fields.

All people, employers, phone numbers and addresses are fictional; universities are real because
the scoring looks institutions up by name. Email domains are example.org / example.com only.

Run: uv run python benchmarks/make_cvs.py   (the image-only CV needs `pdftoppm`, from poppler)
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

from PIL import Image
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from cvscan.models import DegreeLevel, Discipline, Education, ExperienceItem, ExtractedCV, Sector, Seniority

OUT = Path(__file__).resolve().parent / "cvs"

MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MONTHS_FR = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)


def iso(value: str | None, now: str) -> str:
    return now if value == "present" else value or ""


def german(value: str | None, now: str = "heute") -> str:
    if value == "present":
        return now
    year, month = (value or "").split("-")
    return f"{month}/{year}"


def french(value: str | None, now: str = "aujourd'hui") -> str:
    if value == "present":
        return now
    year, month = (value or "").split("-")
    return f"{MONTHS_FR[int(month) - 1]} {year}"


def english(value: str | None, now: str = "Present") -> str:
    if value == "present":
        return now
    parts = (value or "").split("-")
    return parts[0] if len(parts) == 1 else f"{MONTHS_EN[int(parts[1]) - 1]} {parts[0]}"


@dataclass
class Look:
    """How one CV is printed: its section headings, how it writes a date, and its layout."""

    headings: dict[str, str] = field(
        default_factory=lambda: {
            "experience": "Experience",
            "education": "Education",
            "skills": "Skills",
            "languages": "Languages",
            "certifications": "Certifications",
            "publications": "Publications",
            "profile": "Profile",
        }
    )
    role_date: Callable[[str | None], str] = field(default=lambda v: iso(v, "Present"))
    expected: str = "expected"
    layout: str = "single"  # single | two_column | table | scanned
    #: Extra sections, as (heading, lines), printed after the standard ones.
    extra: list[tuple[str, list[str]]] = field(default_factory=list)
    #: The skills line as printed, when it is not just the reference's skills joined by commas.
    skills_text: str | None = None
    #: Institution as printed, by reference institution, when the page abbreviates it.
    printed_institution: dict[str, str] = field(default_factory=dict)


@dataclass
class Sample:
    cv: ExtractedCV
    look: Look


def edu(**kwargs: object) -> Education:
    return Education(**kwargs)  # type: ignore[arg-type]


def role(**kwargs: object) -> ExperienceItem:
    return ExperienceItem(**kwargs)  # type: ignore[arg-type]


GERMAN = Look(
    headings={
        "experience": "Berufserfahrung",
        "education": "Ausbildung",
        "skills": "Kenntnisse",
        "languages": "Sprachen",
        "certifications": "Zertifikate",
        "publications": "Publikationen",
        "profile": "Profil",
    },
    role_date=german,
)
FRENCH = Look(
    headings={
        "experience": "Expérience professionnelle",
        "education": "Formation",
        "skills": "Compétences",
        "languages": "Langues",
        "certifications": "Certifications",
        "publications": "Publications",
        "profile": "Profil",
    },
    role_date=french,
)


SAMPLES: dict[str, Sample] = {
    # German section headings and MM/YYYY dates, "heute" for an ongoing role.
    "lena_hoffmann": Sample(
        ExtractedCV(
            full_name="Lena Hoffmann",
            email="lena.hoffmann@example.org",
            phone="+49 30 5550 1234",
            location="Berlin, Deutschland",
            headline="Backend-Entwicklerin mit Schwerpunkt verteilte Systeme.",
            education=[
                edu(
                    institution="Technische Universität Berlin",
                    institution_country="Germany",
                    degree="M.Sc. Informatik",
                    degree_level=DegreeLevel.masters,
                    field_of_study="Informatik",
                    discipline=Discipline.computing,
                    start_year=2015,
                    end_year=2017,
                ),
                edu(
                    institution="Universität Potsdam",
                    institution_country="Germany",
                    degree="B.Sc. Informatik",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Informatik",
                    discipline=Discipline.computing,
                    start_year=2012,
                    end_year=2015,
                ),
            ],
            experience=[
                role(
                    employer="Spreeufer Logistik GmbH",
                    title="Senior Backend-Entwicklerin",
                    seniority=Seniority.senior,
                    start="2021-04",
                    end="present",
                    is_current=True,
                    location="Berlin",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Verantwortet die Sendungsverfolgung auf Basis von Kafka und Go.",
                ),
                role(
                    employer="Havelsoft AG",
                    title="Softwareentwicklerin",
                    seniority=Seniority.mid,
                    start="2017-09",
                    end="2021-03",
                    location="Potsdam",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Entwickelte Java-Dienste für die Abrechnung von Energieversorgern.",
                ),
            ],
            skills=["Go", "Java", "Kafka", "PostgreSQL", "Kubernetes", "gRPC", "Terraform"],
            languages=["Deutsch", "Englisch"],
        ),
        GERMAN,
    ),
    # French throughout: headings, month names, "aujourd'hui".
    "camille_durand": Sample(
        ExtractedCV(
            full_name="Camille Durand",
            email="camille.durand@example.org",
            phone="+33 6 55 50 12 34",
            location="Lyon, France",
            headline="Ingénieure data, cinq ans de pipelines et d'entrepôts de données.",
            education=[
                edu(
                    institution="Université Claude Bernard Lyon 1",
                    institution_country="France",
                    degree="Master Informatique",
                    degree_level=DegreeLevel.masters,
                    field_of_study="Informatique",
                    discipline=Discipline.computing,
                    start_year=2017,
                    end_year=2019,
                ),
                edu(
                    institution="Université Claude Bernard Lyon 1",
                    institution_country="France",
                    degree="Licence Informatique",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Informatique",
                    discipline=Discipline.computing,
                    start_year=2014,
                    end_year=2017,
                ),
            ],
            experience=[
                role(
                    employer="Rhône Analytique SAS",
                    title="Ingénieure data senior",
                    seniority=Seniority.senior,
                    start="2021-03",
                    end="present",
                    is_current=True,
                    location="Lyon",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Conçoit l'entrepôt de données client et ses pipelines Airflow.",
                ),
                role(
                    employer="Brasserie Numérique",
                    title="Ingénieure data",
                    seniority=Seniority.mid,
                    start="2019-09",
                    end="2021-02",
                    location="Lyon",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="A migré les rapports de vente vers Snowflake et dbt.",
                ),
                role(
                    employer="Rhône Analytique SAS",
                    title="Stagiaire data engineering",
                    seniority=Seniority.intern,
                    start="2019-02",
                    end="2019-07",
                    location="Lyon",
                    is_internship=True,
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Stage de fin d'études sur l'ingestion de données Spark.",
                ),
            ],
            skills=["Python", "Spark", "Airflow", "SQL", "dbt", "Snowflake", "Docker"],
            languages=["Français", "Anglais", "Espagnol"],
            stated_years_experience=5.0,
        ),
        FRENCH,
    ),
    # Two columns: contact, education and skills in a sidebar beside the experience.
    "tomas_rivera": Sample(
        ExtractedCV(
            full_name="Tomás Rivera",
            email="tomas.rivera@example.com",
            phone="+34 600 555 012",
            location="Madrid, Spain",
            links=["https://example.com/tomasrivera"],
            headline="Backend engineer who likes payments, queues and boring, reliable systems.",
            education=[
                edu(
                    institution="Universidad Politécnica de Madrid",
                    institution_country="Spain",
                    degree="Grado en Ingeniería Informática",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Ingeniería Informática",
                    discipline=Discipline.computing,
                    start_year=2013,
                    end_year=2017,
                )
            ],
            experience=[
                role(
                    employer="Meseta Payments",
                    title="Backend Engineer",
                    seniority=Seniority.mid,
                    start="2022-02",
                    end="present",
                    is_current=True,
                    location="Madrid",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Owns the card settlement service and its reconciliation jobs.",
                ),
                role(
                    employer="Tajo Mobility",
                    title="Software Engineer",
                    seniority=Seniority.mid,
                    start="2019-07",
                    end="2022-01",
                    location="Madrid",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Built the trip pricing API in Kotlin and Spring Boot.",
                ),
                role(
                    employer="Ebro Digital",
                    title="Junior Developer",
                    seniority=Seniority.junior,
                    start="2017-09",
                    end="2019-06",
                    location="Zaragoza",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Maintained client e-commerce sites in Java.",
                ),
            ],
            skills=["Java", "Kotlin", "Spring Boot", "PostgreSQL", "Redis", "AWS", "Docker"],
            languages=["Spanish", "English"],
        ),
        Look(layout="two_column", role_date=english),
    ),
    # Academic: year-only appointments, a publication list, teaching and grants.
    "helen_park": Sample(
        ExtractedCV(
            full_name="Helen Park",
            email="helen.park@example.org",
            location="Edinburgh, United Kingdom",
            headline="Lecturer in machine learning working on probabilistic models for scientific data.",
            education=[
                edu(
                    institution="University of Cambridge",
                    institution_country="United Kingdom",
                    degree="PhD Computer Science",
                    degree_level=DegreeLevel.doctorate,
                    field_of_study="Computer Science",
                    discipline=Discipline.computing,
                    start_year=2015,
                    end_year=2019,
                ),
                edu(
                    institution="University of Oxford",
                    institution_country="United Kingdom",
                    degree="MEng Engineering Science",
                    degree_level=DegreeLevel.masters,
                    field_of_study="Engineering Science",
                    discipline=Discipline.engineering,
                    start_year=2011,
                    end_year=2015,
                ),
            ],
            experience=[
                role(
                    employer="University of Edinburgh",
                    title="Lecturer in Machine Learning",
                    # Leads a research group (four PhD students). First written as `mid`; changed to
                    # agree with `leads=True` after every model read it as `lead` (docs/benchmark.md).
                    seniority=Seniority.lead,
                    start="2022",
                    end="present",
                    is_current=True,
                    location="Edinburgh, UK",
                    leads=True,
                    ai_work=True,
                    sector=Sector.academia,
                    summary="Teaches probabilistic machine learning and supervises four PhD students.",
                ),
                role(
                    employer="University of Cambridge",
                    title="Postdoctoral Research Associate",
                    seniority=Seniority.mid,
                    start="2019",
                    end="2021",
                    location="Cambridge, UK",
                    leads=False,
                    ai_work=True,
                    sector=Sector.academia,
                    summary="Developed scalable Gaussian process methods for climate data.",
                ),
                role(
                    employer="Fathom Labs",
                    title="Research Intern",
                    seniority=Seniority.intern,
                    start="2017-06",
                    end="2017-09",
                    location="London, UK",
                    is_internship=True,
                    leads=False,
                    ai_work=True,
                    sector=Sector.industry,
                    summary="Prototyped uncertainty estimates for a demand forecasting model.",
                ),
            ],
            skills=["Python", "JAX", "PyTorch", "Bayesian inference", "Gaussian processes"],
            languages=["English", "Korean"],
            publications_count=6,
        ),
        Look(
            role_date=english,
            headings={
                "experience": "Academic Appointments and Experience",
                "education": "Education",
                "skills": "Technical Skills",
                "languages": "Languages",
                "certifications": "Certifications",
                "publications": "Selected Publications",
                "profile": "Research Statement",
            },
            extra=[
                (
                    "Selected Publications",
                    [
                        "H. Park, J. Moreau. Sparse variational Gaussian processes for gridded climate "
                        "data. <i>NeurIPS</i>, 2023.",
                        "H. Park, A. Lindgren, R. Osei. Calibrated uncertainty for neural surrogates. "
                        "<i>ICML</i>, 2022.",
                        "H. Park. Inducing-point selection with determinantal processes. <i>AISTATS</i>, 2021.",
                        "T. Brandt, H. Park. Probabilistic downscaling of precipitation. <i>Journal of "
                        "Climate Informatics</i>, 2021.",
                        "H. Park, J. Moreau. Structured kernels for spatio-temporal data. <i>UAI</i>, 2020.",
                        "H. Park, M. Doyle. Bayesian optimisation under input noise. <i>AISTATS</i>, 2019.",
                    ],
                ),
                (
                    "Teaching",
                    [
                        "Probabilistic Machine Learning (Year 4 and MSc), 2022 – present.",
                        "Supervision of four PhD students and eleven MSc dissertations.",
                    ],
                ),
                (
                    "Grants",
                    ["Early Career Research Grant, Fictional Science Council, GBP 240,000, 2023 – 2026."],
                ),
            ],
        ),
    ),
    # Career changer: a humanities degree (a Scottish MA, which is undergraduate), a decade of
    # teaching, then a bootcamp listed under education, which is not a degree.
    "owen_mcallister": Sample(
        ExtractedCV(
            full_name="Owen McAllister",
            email="owen.mcallister@example.com",
            phone="+44 7700 900555",
            location="Glasgow, United Kingdom",
            headline="History teacher turned data analyst: nine years of explaining things, four of SQL.",
            education=[
                edu(
                    institution="Merchant City Code School",
                    institution_country="United Kingdom",
                    degree="Data Analytics Bootcamp (12 weeks)",
                    degree_level=DegreeLevel.other,
                    field_of_study="Data Analytics",
                    discipline=Discipline.computing,
                    # The page prints only "2021": the start year is not shown, so it is not known.
                    start_year=None,
                    end_year=2021,
                    conferred_degree=False,
                ),
                edu(
                    institution="University of Glasgow",
                    institution_country="United Kingdom",
                    degree="MA (Hons) History",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="History",
                    discipline=Discipline.humanities,
                    start_year=2007,
                    end_year=2011,
                ),
            ],
            experience=[
                role(
                    employer="Clydebank Housing Trust",
                    title="Data Analyst",
                    seniority=Seniority.mid,
                    start="2021-11",
                    end="present",
                    is_current=True,
                    location="Glasgow",
                    leads=False,
                    ai_work=False,
                    sector=Sector.nonprofit,
                    summary="Builds the repairs and arrears dashboards used by the board.",
                ),
                role(
                    employer="Westerton Academy",
                    title="History Teacher",
                    seniority=Seniority.mid,
                    start="2012-08",
                    end="2021-06",
                    location="Glasgow",
                    leads=False,
                    ai_work=False,
                    sector=Sector.government,
                    summary="Taught history to S1-S6 and ran the school's exam data reporting.",
                ),
            ],
            skills=["SQL", "Python", "Power BI", "Excel", "Tableau"],
            languages=["English"],
        ),
        Look(role_date=english),
    ),
    # Two long unexplained gaps between roles.
    "nadia_kowalski": Sample(
        ExtractedCV(
            full_name="Nadia Kowalski",
            email="nadia.kowalski@example.org",
            phone="+48 22 555 0199",
            location="Warsaw, Poland",
            headline="QA engineer who automates the boring checks so people can test the interesting ones.",
            education=[
                edu(
                    institution="Warsaw University of Technology",
                    institution_country="Poland",
                    degree="BEng Computer Science",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Computer Science",
                    discipline=Discipline.computing,
                    start_year=2007,
                    end_year=2011,
                )
            ],
            experience=[
                role(
                    employer="Vistula Software",
                    title="QA Automation Engineer",
                    seniority=Seniority.mid,
                    start="2022-03",
                    end="present",
                    is_current=True,
                    location="Warsaw",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Maintains the Cypress suite for the customer portal.",
                ),
                role(
                    employer="Mazovia Games",
                    title="QA Engineer",
                    seniority=Seniority.mid,
                    start="2017-01",
                    end="2019-08",
                    location="Warsaw",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Tested multiplayer releases and wrote Selenium checks for the store.",
                ),
                role(
                    employer="Praga Telecom Services",
                    title="Junior Tester",
                    seniority=Seniority.junior,
                    start="2011-10",
                    end="2014-05",
                    location="Warsaw",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Ran manual regression tests on billing software.",
                ),
            ],
            skills=["Selenium", "Cypress", "Python", "Java", "Jenkins", "Postman", "JIRA"],
            languages=["Polish", "English"],
        ),
        Look(),
    ),
    # Overlapping roles: a full-time job, a part-time lectureship and freelance work at once.
    "rafael_costa": Sample(
        ExtractedCV(
            full_name="Rafael Costa",
            email="rafael.costa@example.com",
            phone="+55 11 5555 0134",
            location="São Paulo, Brazil",
            headline="Senior engineer in fintech; also teaches software engineering part-time.",
            education=[
                edu(
                    institution="Universidade de São Paulo",
                    institution_country="Brazil",
                    degree="Bacharelado em Ciência da Computação",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Ciência da Computação",
                    discipline=Discipline.computing,
                    start_year=2010,
                    end_year=2013,
                )
            ],
            experience=[
                role(
                    employer="Paulista Fintech",
                    title="Senior Software Engineer",
                    seniority=Seniority.senior,
                    start="2018-05",
                    end="present",
                    is_current=True,
                    location="São Paulo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Leads design of the instant-payments ledger.",
                ),
                role(
                    employer="Universidade Presbiteriana Mackenzie",
                    title="Part-time Lecturer, Software Engineering",
                    seniority=Seniority.mid,
                    start="2020-02",
                    end="2023-12",
                    location="São Paulo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.academia,
                    summary="Taught the evening software engineering course.",
                ),
                role(
                    employer="Self-employed",
                    title="Freelance Software Consultant",
                    seniority=Seniority.mid,
                    start="2019-03",
                    end="2021-06",
                    location="Remote",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Built inventory APIs for three small retailers.",
                ),
                role(
                    employer="Ipiranga Logística",
                    title="Software Engineer",
                    seniority=Seniority.mid,
                    start="2014-01",
                    end="2018-04",
                    location="São Paulo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Wrote the route planning service in Python.",
                ),
            ],
            skills=["Python", "Go", "AWS", "Kafka", "PostgreSQL", "Terraform"],
            languages=["Portuguese", "English", "Spanish"],
        ),
        Look(role_date=english),
    ),
    # Image-only: the page is a picture, with no text layer. A text-only provider cannot read it.
    "aisha_bello": Sample(
        ExtractedCV(
            full_name="Aisha Bello",
            email="aisha.bello@example.org",
            phone="+234 801 555 0123",
            location="Lagos, Nigeria",
            headline="QA engineer for e-commerce and payments.",
            education=[
                edu(
                    institution="University of Lagos",
                    institution_country="Nigeria",
                    degree="BSc Computer Science",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Computer Science",
                    discipline=Discipline.computing,
                    start_year=2014,
                    end_year=2018,
                )
            ],
            experience=[
                role(
                    employer="Lekki Commerce",
                    title="QA Engineer",
                    seniority=Seniority.mid,
                    start="2021-04",
                    end="present",
                    is_current=True,
                    location="Lagos",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Owns release testing for the checkout and payments flows.",
                ),
                role(
                    employer="Ikeja Systems",
                    title="Software Tester",
                    seniority=Seniority.junior,
                    start="2018-09",
                    end="2021-03",
                    location="Lagos",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Tested banking apps manually and with Selenium.",
                ),
            ],
            skills=["Selenium", "Python", "SQL", "Postman", "JIRA", "Git"],
            languages=["English", "Hausa", "Yoruba"],
        ),
        Look(layout="scanned"),
    ),
    # Month names, a promotion ladder at one employer, a certification.
    "kenji_watanabe": Sample(
        ExtractedCV(
            full_name="Kenji Watanabe",
            email="kenji.watanabe@example.com",
            phone="+81 3 5555 0147",
            location="Tokyo, Japan",
            headline="Engineering leader for retail platforms; fourteen years from engineer to director.",
            education=[
                edu(
                    institution="Keio University",
                    institution_country="Japan",
                    degree="MSc Computer Science",
                    degree_level=DegreeLevel.masters,
                    field_of_study="Computer Science",
                    discipline=Discipline.computing,
                    start_year=2010,
                    end_year=2012,
                ),
                edu(
                    institution="Keio University",
                    institution_country="Japan",
                    degree="BEng Information Engineering",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Information Engineering",
                    discipline=Discipline.computing,
                    start_year=2006,
                    end_year=2010,
                ),
            ],
            experience=[
                role(
                    employer="Sakura Retail Tech",
                    title="Director of Engineering",
                    seniority=Seniority.director,
                    start="2022-04",
                    end="present",
                    is_current=True,
                    location="Tokyo",
                    leads=True,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Runs four teams, 38 engineers, across checkout, search and inventory.",
                ),
                role(
                    employer="Sakura Retail Tech",
                    title="Engineering Manager",
                    seniority=Seniority.manager,
                    start="2019-01",
                    end="2022-03",
                    location="Tokyo",
                    leads=True,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Managed the search team through its move to GCP.",
                ),
                role(
                    employer="Sakura Retail Tech",
                    title="Senior Software Engineer",
                    seniority=Seniority.senior,
                    start="2016-06",
                    end="2018-12",
                    location="Tokyo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Rebuilt the product catalogue service in Go.",
                ),
                role(
                    employer="Kanda Systems",
                    title="Software Engineer",
                    seniority=Seniority.mid,
                    start="2012-04",
                    end="2016-05",
                    location="Tokyo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Built order management systems for wholesale clients in Java.",
                ),
            ],
            skills=["Java", "Go", "GCP", "Kubernetes", "BigQuery", "Spanner"],
            languages=["Japanese", "English"],
            certifications=["Google Cloud Professional Cloud Architect"],
            stated_years_experience=14.0,
        ),
        Look(role_date=english),
    ),
    # A student: degree in progress, a co-op, an internship and a current teaching assistantship.
    "maya_goldberg": Sample(
        ExtractedCV(
            full_name="Maya Goldberg",
            email="maya.goldberg@example.org",
            phone="+1 617 555 0182",
            location="Boston, United States",
            headline="Computer science student looking for a new-graduate software role from mid-2027.",
            education=[
                edu(
                    institution="Northeastern University",
                    institution_country="United States",
                    degree="B.S. Computer Science",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Computer Science",
                    discipline=Discipline.computing,
                    gpa_raw="3.8/4.0",
                    gpa_value=3.8,
                    gpa_scale=4.0,
                    gpa_fraction=0.95,
                    start_year=2023,
                    end_year=2027,
                    in_progress=True,
                )
            ],
            experience=[
                role(
                    employer="Northeastern University",
                    title="Teaching Assistant, Fundamentals of Computer Science",
                    seniority=Seniority.junior,
                    start="2024-09",
                    end="present",
                    is_current=True,
                    location="Boston, MA",
                    leads=False,
                    ai_work=False,
                    sector=Sector.academia,
                    summary="Runs weekly labs and grades assignments for 60 students.",
                ),
                role(
                    employer="Harborview Health Tech",
                    title="Software Engineering Co-op",
                    seniority=Seniority.intern,
                    start="2025-07",
                    end="2025-12",
                    location="Boston, MA",
                    is_internship=True,
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Built React screens for the patient scheduling app.",
                ),
                role(
                    employer="Back Bay Analytics",
                    title="Data Intern",
                    seniority=Seniority.intern,
                    start="2024-06",
                    end="2024-08",
                    location="Boston, MA",
                    is_internship=True,
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Cleaned survey data and automated a weekly SQL report.",
                ),
            ],
            skills=["Python", "Java", "React", "SQL", "Git"],
            languages=["English", "Hebrew"],
        ),
        Look(role_date=english, expected="expected"),
    ),
    # Tables: experience and education laid out as rows with the dates in the first column.
    "samuel_mensah": Sample(
        ExtractedCV(
            full_name="Samuel Mensah",
            email="samuel.mensah@example.com",
            phone="+233 20 555 0177",
            location="Accra, Ghana",
            headline="Network engineer: enterprise routing, campus networks and their security.",
            education=[
                edu(
                    institution="University of Ghana",
                    institution_country="Ghana",
                    degree="MSc Information Technology",
                    degree_level=DegreeLevel.masters,
                    field_of_study="Information Technology",
                    discipline=Discipline.computing,
                    start_year=2019,
                    end_year=2021,
                ),
                edu(
                    institution="Kwame Nkrumah University of Science and Technology",
                    institution_country="Ghana",
                    degree="BSc Computer Engineering",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Computer Engineering",
                    discipline=Discipline.computing,
                    start_year=2012,
                    end_year=2016,
                ),
            ],
            experience=[
                role(
                    employer="Volta Connect",
                    title="Network Engineer",
                    seniority=Seniority.mid,
                    start="2020-10",
                    end="present",
                    is_current=True,
                    location="Accra",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Runs BGP and OSPF for the regional fibre backbone.",
                ),
                role(
                    employer="Osu Data Services",
                    title="Network Support Technician",
                    seniority=Seniority.junior,
                    start="2017-02",
                    end="2020-09",
                    location="Accra",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Supported campus networks for corporate clients.",
                ),
                role(
                    employer="Tema Harbour Logistics",
                    title="IT Intern",
                    seniority=Seniority.intern,
                    start="2016-06",
                    end="2016-12",
                    location="Tema",
                    is_internship=True,
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Helped replace the warehouse wireless network.",
                ),
            ],
            skills=["Cisco IOS", "BGP", "OSPF", "Linux", "Python", "Network Security"],
            languages=["English", "Twi"],
            certifications=["CCNA", "CCNP Enterprise"],
        ),
        Look(layout="table", role_date=english),
    ),
    # Abbreviations ("Sr.", "Univ.") and skills grouped under category labels.
    "ingrid_solberg": Sample(
        ExtractedCV(
            full_name="Ingrid Solberg",
            email="ingrid.solberg@example.org",
            phone="+47 22 55 50 10",
            location="Oslo, Norway",
            headline="DevOps engineer: infrastructure as code, Kubernetes and keeping cloud bills honest.",
            education=[
                edu(
                    institution="University of Oslo",
                    institution_country="Norway",
                    degree="MSc Informatics",
                    degree_level=DegreeLevel.masters,
                    field_of_study="Informatics",
                    discipline=Discipline.computing,
                    start_year=2011,
                    end_year=2013,
                ),
                edu(
                    institution="Norwegian University of Science and Technology",
                    institution_country="Norway",
                    degree="BSc Informatics",
                    degree_level=DegreeLevel.bachelors,
                    field_of_study="Informatics",
                    discipline=Discipline.computing,
                    start_year=2008,
                    end_year=2011,
                ),
            ],
            experience=[
                role(
                    employer="Fjordline Cloud AS",
                    title="Sr. DevOps Engineer",
                    seniority=Seniority.senior,
                    start="2020-01",
                    end="present",
                    is_current=True,
                    location="Oslo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Owns the Terraform estate across AWS and Azure.",
                ),
                role(
                    employer="Nordlys Media",
                    title="DevOps Engineer",
                    seniority=Seniority.mid,
                    start="2016-08",
                    end="2019-12",
                    location="Oslo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.industry,
                    summary="Moved the streaming backend onto Kubernetes.",
                ),
                role(
                    employer="Univ. of Oslo",
                    title="Systems Administrator",
                    seniority=Seniority.mid,
                    start="2013-06",
                    end="2016-07",
                    location="Oslo",
                    leads=False,
                    ai_work=False,
                    sector=Sector.academia,
                    summary="Ran the department's servers and backups.",
                ),
            ],
            skills=["AWS", "Azure", "Terraform", "Ansible", "Docker", "Kubernetes", "Python", "Bash"],
            languages=["Norwegian", "English"],
            certifications=["AWS Certified DevOps Engineer - Professional"],
        ),
        Look(
            skills_text="<b>Cloud:</b> AWS, Azure &nbsp; <b>IaC:</b> Terraform, Ansible &nbsp; "
            "<b>Containers:</b> Docker, Kubernetes &nbsp; <b>Scripting:</b> Python, Bash",
            printed_institution={
                "University of Oslo": "Univ. of Oslo",
                "Norwegian University of Science and Technology": (
                    "Norwegian University of Science and Technology (NTNU)"
                ),
            },
        ),
    ),
}


# ----------------------------------------------------------------------------- rendering


def styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "name": ParagraphStyle("name", parent=base["Title"], fontSize=20, leading=24, alignment=TA_LEFT, spaceAfter=2),
        "contact": ParagraphStyle("contact", parent=base["Normal"], fontSize=9, textColor="#444444", spaceAfter=8),
        "section": ParagraphStyle(
            "section", parent=base["Heading2"], fontSize=11, leading=13, spaceBefore=10, spaceAfter=2
        ),
        "role": ParagraphStyle("role", parent=base["Normal"], fontSize=10, leading=13),
        "meta": ParagraphStyle("meta", parent=base["Normal"], fontSize=8.5, leading=11, textColor="#555555"),
        "body": ParagraphStyle("body", parent=base["Normal"], fontSize=9.5, leading=12, spaceAfter=4),
        "small": ParagraphStyle("small", parent=base["Normal"], fontSize=8.5, leading=11, spaceAfter=3),
    }


def years(education: Education, look: Look) -> str:
    if education.in_progress:
        return f"{education.start_year} – {look.expected} {education.end_year}"
    if education.start_year:
        return f"{education.start_year} – {education.end_year}"
    return str(education.end_year or "")


def institution(education: Education, look: Look) -> str:
    return look.printed_institution.get(education.institution, education.institution)


def contact_line(cv: ExtractedCV) -> str:
    return " · ".join(filter(None, [cv.email, cv.phone, cv.location, *cv.links]))


def section(flow: list[Flowable], title: str, s: dict[str, ParagraphStyle]) -> None:
    flow.append(Paragraph(title.upper(), s["section"]))
    flow.append(HRFlowable(width="100%", thickness=0.5, color="#bbbbbb", spaceAfter=4))


def experience_flow(cv: ExtractedCV, look: Look, s: dict[str, ParagraphStyle]) -> list[Flowable]:
    flow: list[Flowable] = []
    for job in cv.experience:
        flow.append(Paragraph(f"<b>{job.title}</b>, {job.employer}", s["role"]))
        flow.append(
            Paragraph(f"{look.role_date(job.start)} – {look.role_date(job.end)}   |   {job.location or ''}", s["meta"])
        )
        if job.summary:
            flow.append(Paragraph(job.summary, s["body"]))
    return flow


def education_flow(cv: ExtractedCV, look: Look, s: dict[str, ParagraphStyle]) -> list[Flowable]:
    flow: list[Flowable] = []
    for one in cv.education:
        flow.append(Paragraph(f"<b>{one.degree}</b>, {institution(one, look)}", s["role"]))
        detail = [years(one, look), f"GPA {one.gpa_raw}" if one.gpa_raw else ""]
        flow.append(Paragraph("   |   ".join(d for d in detail if d), s["meta"]))
    return flow


def lists_flow(cv: ExtractedCV, look: Look, s: dict[str, ParagraphStyle]) -> list[Flowable]:
    flow: list[Flowable] = []
    for key, values in (("skills", cv.skills), ("languages", cv.languages), ("certifications", cv.certifications)):
        if values:
            section(flow, look.headings[key], s)
            text = look.skills_text if key == "skills" and look.skills_text else ", ".join(values)
            flow.append(Paragraph(text, s["body"]))
    for title, lines in look.extra:
        section(flow, title, s)
        flow.extend(Paragraph(line, s["small"]) for line in lines)
    return flow


def single(cv: ExtractedCV, look: Look) -> list[Flowable]:
    s = styles()
    flow: list[Flowable] = [Paragraph(cv.full_name or "", s["name"]), Paragraph(contact_line(cv), s["contact"])]
    if cv.headline:
        flow.append(Paragraph(cv.headline, s["body"]))
    section(flow, look.headings["experience"], s)
    flow += experience_flow(cv, look, s)
    section(flow, look.headings["education"], s)
    flow += education_flow(cv, look, s)
    return flow + lists_flow(cv, look, s)


def two_column(cv: ExtractedCV, look: Look) -> list[Flowable]:
    s = styles()
    side: list[Flowable] = []
    section(side, "Contact", s)
    side += [Paragraph(part, s["small"]) for part in filter(None, [cv.email, cv.phone, cv.location, *cv.links])]
    section(side, look.headings["education"], s)
    side += education_flow(cv, look, s)
    side += lists_flow(cv, look, s)
    main: list[Flowable] = []
    section(main, look.headings["profile"], s)
    main.append(Paragraph(cv.headline or "", s["body"]))
    section(main, look.headings["experience"], s)
    main += experience_flow(cv, look, s)
    # One table row per line, sidebar beside main text, so the page's text runs across both columns
    # line by line -- as many real two-column CVs do -- and a reader has to untangle them.
    rows = [[left or "", right or ""] for left, right in zip_longest(side, main)]
    table = Table(rows, colWidths=[62 * mm, 110 * mm])
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f3f6")),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ]
        )
    )
    return [Paragraph(cv.full_name or "", s["name"]), Spacer(1, 3 * mm), table]


def tabular(cv: ExtractedCV, look: Look) -> list[Flowable]:
    s = styles()
    flow: list[Flowable] = [Paragraph(cv.full_name or "", s["name"]), Paragraph(contact_line(cv), s["contact"])]
    if cv.headline:
        flow.append(Paragraph(cv.headline, s["body"]))
    grid = TableStyle(
        [
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#999999")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e9ee")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]
    )
    section(flow, look.headings["experience"], s)
    rows: list[list[Flowable | str]] = [["Period", "Position", "Organisation", "Location"]]
    for job in cv.experience:
        period = f"{look.role_date(job.start)} – {look.role_date(job.end)}"
        rows.append([Paragraph(period, s["small"]), Paragraph(job.title or "", s["small"]), job.employer, job.location])
    flow.append(Table(rows, colWidths=[38 * mm, 52 * mm, 50 * mm, 30 * mm], style=grid))
    section(flow, look.headings["education"], s)
    rows = [["Years", "Qualification", "Institution"]]
    for one in cv.education:
        rows.append(
            [years(one, look), Paragraph(one.degree or "", s["small"]), Paragraph(institution(one, look), s["small"])]
        )
    flow.append(Table(rows, colWidths=[28 * mm, 60 * mm, 82 * mm], style=grid))
    return flow + lists_flow(cv, look, s)


LAYOUTS = {"single": single, "two_column": two_column, "table": tabular, "scanned": single}


def render(sample: Sample, path: Path) -> None:
    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=sample.cv.full_name or path.stem,
        author=sample.cv.full_name or "",
        # Fixed so a regenerated PDF is byte-identical when nothing changed.
        invariant=True,
    )
    doc.build(LAYOUTS[sample.look.layout](sample.cv, sample.look))
    if sample.look.layout == "scanned":
        to_image_only(path)


def to_image_only(path: Path) -> None:
    """Replace a PDF with a picture of its pages: what a scanner produces, with no text layer."""
    if shutil.which("pdftoppm") is None:
        raise SystemExit("pdftoppm (poppler-utils) is needed to render the image-only CV")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", "120", "-gray", "-png", str(path), f"{tmp}/page"], check=True)
        pages = [Image.open(p).convert("L") for p in sorted(Path(tmp).glob("page*.png"))]
        pages[0].save(path, "PDF", resolution=120.0, save_all=True, append_images=pages[1:])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for slug, sample in SAMPLES.items():
        pdf = OUT / f"{slug}.pdf"
        render(sample, pdf)
        reference = pdf.with_suffix(pdf.suffix + ".cv.json")
        reference.write_text(
            json.dumps(sample.cv.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"wrote {pdf.name} and {reference.name}")


if __name__ == "__main__":
    main()
