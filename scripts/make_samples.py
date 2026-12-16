"""Generate the sample CV corpus in `samples/`.

Each candidate is defined once as an `ExtractedCV`, then written twice: rendered to a PDF
that looks like a real CV, and dumped as the `.cv.json` sidecar that `cvscan ingest
--backend sidecar` reads. The sidecars are therefore ground truth rather than model
output, which is what makes the demo runnable without API credentials -- and what makes
them a useful check on a real extraction run (`--backend llm --force`).

Run: uv run python scripts/make_samples.py
"""

from __future__ import annotations

import json
from pathlib import Path

from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

from cvscan.models import DegreeLevel, Education, ExperienceItem, ExtractedCV, Seniority

OUT = Path(__file__).resolve().parent.parent / "samples"


def cv(**kwargs) -> ExtractedCV:
    return ExtractedCV(**kwargs)


CANDIDATES: dict[str, ExtractedCV] = {
    "amina_rahman": cv(
        full_name="Amina Rahman",
        email="amina.rahman@example.com",
        phone="+974 5555 0142",
        location="Doha, Qatar",
        links=["https://github.com/aminarahman"],
        headline="NLP research engineer working on Arabic language models and retrieval systems.",
        education=[
            Education(
                institution="Hamad Bin Khalifa University",
                institution_country="Qatar",
                degree="PhD Computer Science",
                degree_level=DegreeLevel.doctorate,
                field_of_study="Natural Language Processing",
                gpa_raw="3.92/4.0",
                gpa_value=3.92,
                gpa_scale=4.0,
                gpa_fraction=0.98,
                start_year=2016,
                end_year=2020,
            ),
            Education(
                institution="Qatar University",
                institution_country="Qatar",
                degree="BSc Computer Engineering",
                degree_level=DegreeLevel.bachelors,
                field_of_study="Computer Engineering",
                gpa_raw="3.71/4.0",
                gpa_value=3.71,
                gpa_scale=4.0,
                gpa_fraction=0.93,
                honors="Dean's List, all semesters",
                start_year=2012,
                end_year=2016,
            ),
        ],
        experience=[
            ExperienceItem(
                employer="Northwind Research Institute",
                title="Senior Research Scientist",
                seniority=Seniority.senior,
                start="2021-03",
                end="present",
                is_current=True,
                location="Doha, Qatar",
                summary="Leads Arabic LLM evaluation work and a retrieval pipeline over classical Arabic texts.",
            ),
            ExperienceItem(
                employer="Peninsula Telecom",
                title="Machine Learning Engineer",
                seniority=Seniority.mid,
                start="2020-01",
                end="2021-02",
                location="Doha, Qatar",
                summary="Built churn models and an Arabic support-ticket classifier.",
            ),
            ExperienceItem(
                employer="Northwind Research Institute",
                title="Research Intern",
                seniority=Seniority.intern,
                start="2015-06",
                end="2015-09",
                is_internship=True,
                summary="Annotated a dialectal Arabic corpus and ran baseline experiments.",
            ),
        ],
        skills=[
            "Python",
            "PyTorch",
            "Transformers",
            "Arabic NLP",
            "Retrieval-Augmented Generation",
            "Kubernetes",
            "SQL",
            "Docker",
        ],
        languages=["Arabic", "English", "French"],
        certifications=["AWS Certified Machine Learning - Specialty"],
        publications_count=14,
    ),
    "daniel_okafor": cv(
        full_name="Daniel Okafor",
        email="d.okafor@example.com",
        phone="+44 7700 900123",
        location="London, United Kingdom",
        links=["https://linkedin.com/in/danielokafor"],
        headline="Platform engineering lead. Kubernetes, observability, cost control at scale.",
        education=[
            Education(
                institution="Imperial College London",
                institution_country="United Kingdom",
                degree="MEng Computing",
                degree_level=DegreeLevel.masters,
                field_of_study="Computing",
                gpa_raw="First Class Honours",
                gpa_fraction=0.9,
                honors="First Class Honours",
                start_year=2009,
                end_year=2013,
            )
        ],
        experience=[
            ExperienceItem(
                employer="Monzo",
                title="Staff Platform Engineer",
                seniority=Seniority.lead,
                start="2019-05",
                end="present",
                is_current=True,
                location="London, UK",
                summary="Owns the multi-tenant Kubernetes platform and the service mesh migration.",
            ),
            ExperienceItem(
                employer="Skyscanner",
                title="Senior Site Reliability Engineer",
                seniority=Seniority.senior,
                start="2016-02",
                end="2019-04",
                location="Edinburgh, UK",
                summary="Ran the incident programme and cut alert noise by three quarters.",
            ),
            ExperienceItem(
                employer="Rackspace",
                title="Systems Engineer",
                seniority=Seniority.mid,
                start="2013-09",
                end="2016-01",
                location="London, UK",
                summary="Automated fleet provisioning across three regions.",
            ),
        ],
        skills=["Kubernetes", "Go", "Terraform", "Prometheus", "AWS", "Linux", "Python", "Istio"],
        languages=["English"],
        certifications=["Certified Kubernetes Administrator"],
    ),
    "priya_venkatesan": cv(
        full_name="Priya Venkatesan",
        email="priya.v@example.com",
        location="Bengaluru, India",
        headline="Data scientist, three years in demand forecasting and pricing.",
        education=[
            Education(
                institution="Indian Institute of Technology Bombay",
                institution_country="India",
                degree="B.Tech Electrical Engineering",
                degree_level=DegreeLevel.bachelors,
                field_of_study="Electrical Engineering",
                gpa_raw="8.6/10",
                gpa_value=8.6,
                gpa_scale=10.0,
                gpa_fraction=0.86,
                start_year=2017,
                end_year=2021,
            )
        ],
        experience=[
            ExperienceItem(
                employer="Flipkart",
                title="Data Scientist II",
                seniority=Seniority.mid,
                start="2022-07",
                end="present",
                is_current=True,
                location="Bengaluru, India",
                summary="Owns demand forecasting for two grocery categories.",
            ),
            ExperienceItem(
                employer="Swiggy",
                title="Data Analyst",
                seniority=Seniority.junior,
                start="2021-08",
                end="2022-06",
                location="Bengaluru, India",
                summary="Built pricing dashboards and ran A/B analyses.",
            ),
        ],
        skills=["Python", "pandas", "scikit-learn", "SQL", "Airflow", "Tableau", "Statistics"],
        languages=["Tamil", "Hindi", "English"],
    ),
    "youssef_haddad": cv(
        full_name="Youssef Haddad",
        email="y.haddad@example.com",
        location="Beirut, Lebanon",
        headline="Backend engineer moving into engineering management.",
        education=[
            Education(
                institution="American University of Beirut",
                institution_country="Lebanon",
                degree="MSc Computer Science",
                degree_level=DegreeLevel.masters,
                field_of_study="Distributed Systems",
                gpa_raw="86%",
                gpa_value=86.0,
                gpa_scale=100.0,
                gpa_fraction=0.86,
                start_year=2013,
                end_year=2015,
            ),
            Education(
                institution="Beirut Arab University",
                institution_country="Lebanon",
                degree="BSc Computer Science",
                degree_level=DegreeLevel.bachelors,
                gpa_raw="Very Good",
                gpa_fraction=0.8,
                start_year=2009,
                end_year=2013,
            ),
        ],
        experience=[
            ExperienceItem(
                employer="Anghami",
                title="Engineering Manager",
                seniority=Seniority.manager,
                start="2021-01",
                end="present",
                is_current=True,
                location="Beirut, Lebanon",
                summary="Manages two backend squads covering catalogue and playback.",
            ),
            ExperienceItem(
                employer="Murex",
                title="Senior Software Engineer",
                seniority=Seniority.senior,
                start="2015-09",
                end="2019-06",
                location="Beirut, Lebanon",
                summary="Built pricing services for fixed income desks.",
            ),
        ],
        skills=["Java", "Kotlin", "Spring Boot", "PostgreSQL", "Kafka", "gRPC", "AWS"],
        languages=["Arabic", "English", "French"],
    ),
    "sara_lindqvist": cv(
        full_name="Sara Lindqvist",
        email="sara.lindqvist@example.com",
        location="Stockholm, Sweden",
        headline="Recent graduate looking for a first computer vision role.",
        education=[
            Education(
                institution="KTH Royal Institute of Technology",
                institution_country="Sweden",
                degree="MSc Machine Learning",
                degree_level=DegreeLevel.masters,
                field_of_study="Machine Learning",
                gpa_raw="4.6/5.0",
                gpa_value=4.6,
                gpa_scale=5.0,
                gpa_fraction=0.92,
                start_year=2022,
                end_year=2024,
            )
        ],
        experience=[
            ExperienceItem(
                employer="Ericsson",
                title="Machine Learning Intern",
                seniority=Seniority.intern,
                start="2023-06",
                end="2023-12",
                is_internship=True,
                location="Stockholm, Sweden",
                summary="Worked on anomaly detection for radio telemetry.",
            )
        ],
        skills=["Python", "PyTorch", "OpenCV", "NumPy", "Computer Vision", "Git"],
        languages=["Swedish", "English"],
        publications_count=1,
    ),
    "marcus_bell": cv(
        full_name="Marcus Bell",
        email="marcus.bell@example.com",
        location="Austin, United States",
        headline="Infrastructure engineer. Career break 2019-2021 for full-time caregiving.",
        education=[
            Education(
                institution="Austin Community College",
                institution_country="United States",
                degree="Associate of Applied Science, Network Administration",
                degree_level=DegreeLevel.associate,
                field_of_study="Network Administration",
                start_year=2006,
                end_year=2008,
            )
        ],
        experience=[
            ExperienceItem(
                employer="Indeed",
                title="Infrastructure Engineer",
                seniority=Seniority.senior,
                start="2021-09",
                end="present",
                is_current=True,
                location="Austin, TX",
                summary="Runs the internal build fleet and its capacity planning.",
            ),
            ExperienceItem(
                employer="Dell",
                title="Systems Administrator",
                seniority=Seniority.mid,
                start="2010-03",
                end="2019-01",
                location="Round Rock, TX",
                summary="Maintained storage and virtualization estates for internal engineering.",
            ),
        ],
        skills=["Linux", "Ansible", "VMware", "Bash", "Networking", "Jenkins"],
        languages=["English"],
    ),
    "chen_wei": cv(
        full_name="Chen Wei",
        email="chen.wei@example.com",
        location="Singapore",
        headline="Quantitative developer, ten years across market making and risk.",
        education=[
            Education(
                institution="National University of Singapore",
                institution_country="Singapore",
                degree="BSc Mathematics",
                degree_level=DegreeLevel.bachelors,
                field_of_study="Mathematics",
                start_year=2010,
                end_year=2014,
            )
        ],
        experience=[
            ExperienceItem(
                employer="Optiver",
                title="Quantitative Developer",
                seniority=Seniority.senior,
                start="2018-04",
                end="present",
                is_current=True,
                location="Singapore",
                summary="Owns the low-latency pricing library for APAC options.",
            ),
            ExperienceItem(
                employer="DBS Bank",
                title="Risk Analyst",
                seniority=Seniority.mid,
                start="2014-08",
                end="2018-03",
                location="Singapore",
                summary="Built counterparty risk models and their daily reporting.",
            ),
        ],
        skills=["C++", "Python", "Rust", "Options Pricing", "Linux", "Statistics", "Redis"],
        languages=["Mandarin", "English"],
    ),
    "fatima_zahra_alaoui": cv(
        full_name="Fatima Zahra Alaoui",
        email="fz.alaoui@example.com",
        location="Casablanca, Morocco",
        headline="Full-stack developer, self-taught, five years shipping product.",
        education=[
            Education(
                institution="Institut Specialise de Technologie Appliquee",
                institution_country="Morocco",
                degree="Diploma in Software Development",
                degree_level=DegreeLevel.diploma,
                field_of_study="Software Development",
                start_year=2017,
                end_year=2019,
            )
        ],
        experience=[
            ExperienceItem(
                employer="Chari",
                title="Full-Stack Developer",
                seniority=Seniority.mid,
                start="2021-02",
                end="present",
                is_current=True,
                location="Casablanca, Morocco",
                summary="Ships the merchant ordering app end to end.",
            ),
            ExperienceItem(
                employer="Freelance",
                title="Web Developer",
                seniority=Seniority.junior,
                start="2019-06",
                end="2021-01",
                location="Remote",
                summary="Delivered storefronts and dashboards for small retailers.",
            ),
        ],
        skills=["TypeScript", "React", "Node.js", "PostgreSQL", "Docker", "Next.js", "Python"],
        languages=["Arabic", "French", "English"],
    ),
}


def styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "name": ParagraphStyle("name", parent=base["Title"], fontSize=20, leading=24, alignment=TA_LEFT, spaceAfter=2),
        "contact": ParagraphStyle("contact", parent=base["Normal"], fontSize=9, textColor="#444444", spaceAfter=8),
        "section": ParagraphStyle(
            "section",
            parent=base["Heading2"],
            fontSize=11,
            leading=13,
            spaceBefore=10,
            spaceAfter=2,
            textColor="#222222",
        ),
        "role": ParagraphStyle("role", parent=base["Normal"], fontSize=10, leading=13, spaceAfter=0),
        "meta": ParagraphStyle(
            "meta", parent=base["Normal"], fontSize=8.5, leading=11, textColor="#555555", spaceAfter=1
        ),
        "body": ParagraphStyle("body", parent=base["Normal"], fontSize=9.5, leading=12, spaceAfter=4),
    }


def render_pdf(cv_data: ExtractedCV, path: Path) -> None:
    s = styles()
    flow = [Paragraph(cv_data.full_name or "Unnamed", s["name"])]
    contact = " · ".join(filter(None, [cv_data.email, cv_data.phone, cv_data.location, *cv_data.links]))
    flow.append(Paragraph(contact, s["contact"]))
    if cv_data.headline:
        flow.append(Paragraph(cv_data.headline, s["body"]))

    def section(title: str) -> None:
        flow.append(Paragraph(title.upper(), s["section"]))
        flow.append(HRFlowable(width="100%", thickness=0.5, color="#bbbbbb", spaceAfter=4))

    if cv_data.experience:
        section("Experience")
        for role in cv_data.experience:
            end = "Present" if role.is_current else (role.end or "")
            flow.append(Paragraph(f"<b>{role.title}</b>, {role.employer}", s["role"]))
            flow.append(Paragraph(f"{role.start or ''} – {end}   |   {role.location or ''}", s["meta"]))
            if role.summary:
                flow.append(Paragraph(role.summary, s["body"]))

    if cv_data.education:
        section("Education")
        for edu in cv_data.education:
            flow.append(Paragraph(f"<b>{edu.degree}</b>, {edu.institution}", s["role"]))
            detail = [
                str(edu.end_year) if edu.end_year else "",
                f"GPA {edu.gpa_raw}" if edu.gpa_raw else "",
                edu.honors or "",
            ]
            flow.append(Paragraph("   |   ".join(d for d in detail if d), s["meta"]))

    for title, values in (
        ("Skills", cv_data.skills),
        ("Languages", cv_data.languages),
        ("Certifications", cv_data.certifications),
    ):
        if values:
            section(title)
            flow.append(Paragraph(", ".join(values), s["body"]))

    if cv_data.publications_count:
        section("Publications")
        flow.append(Paragraph(f"{cv_data.publications_count} peer-reviewed publications.", s["body"]))

    flow.append(Spacer(1, 4 * mm))
    SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=cv_data.full_name or path.stem,
        author=cv_data.full_name or "",
    ).build(flow)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for slug, cv_data in CANDIDATES.items():
        pdf = OUT / f"{slug}.pdf"
        render_pdf(cv_data, pdf)
        sidecar = pdf.with_suffix(pdf.suffix + ".cv.json")
        sidecar.write_text(
            json.dumps(cv_data.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"wrote {pdf.name} and {sidecar.name}")


if __name__ == "__main__":
    main()
