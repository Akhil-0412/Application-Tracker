"""Labelled JD x resume pairs. Requirement tuples: (text, regex the mock judge looks for, is_core)."""

def jd(title, must, nice, extra="", intro="We are hiring to grow our AI team in the UK."):
    text = (f"{title}\n{intro}\nEssential requirements:\n" + "\n".join(f"- {m[0]}" for m in must)
            + "\nDesirable:\n" + "\n".join(f"- {n[0]}" for n in nice) + f"\n{extra}\n")
    return text

# (id, resume, band, title, must, nice, seniority, years, extra)
def R(t, rx, core=True): return (t, rx, core)
PY = R("Python programming", r"Python")
SQL = R("SQL", r"\bSQL\b")
PT = R("PyTorch", r"PyTorch")
DK = R("Docker", r"Docker")
SK = R("scikit-learn", r"scikit-learn")

PAIRS = [
 ("ml-01", "ml_engineer", "fit", "Junior Machine Learning Engineer", [PY, PT, DK, SQL],
  [R("MLflow", r"MLflow", False), R("FastAPI", r"FastAPI", False), R("AWS", r"AWS", False)], "junior", None, "Salary £32,000 - £38,000."),
 ("ml-02", "ml_engineer", "fit", "Graduate AI Engineer", [PY, R("Hugging Face transformers", r"Hugging Face"), R("FastAPI", r"FastAPI"), R("Git", r"\bGit\b", False)],
  [R("RAG pipelines", r"RAG", False), R("vector databases", r"FAISS", False), R("CI/CD", r"GitHub Actions", False)], "graduate", None, ""),
 ("ml-03", "ml_engineer", "fit", "Associate ML Engineer, Computer Vision", [PY, PT, R("object detection", r"YOLO"), SK],
  [DK, R("AWS SageMaker", r"SageMaker", False)], "associate", 1, "1 year of experience in ML preferred."),
 ("ml-04", "ml_engineer", "fit", "LLM Engineering Intern", [PY, R("LLM applications", r"\bLLM\b"), R("Git", r"\bGit\b", False)],
  [R("RAG", r"RAG", False), R("evaluation of model outputs", r"evaluation", False)], "intern", None, ""),
 ("ml-05", "ml_engineer", "partial", "Junior ML Engineer, Platform", [PY, PT, R("Kubernetes", r"Kubernetes"), DK],
  [R("Airflow", r"Airflow", False), R("MLflow", r"MLflow", False), R("Spark", r"\bSpark\b", False)], "junior", None, ""),
 ("ml-06", "ml_engineer", "partial", "Graduate AI Engineer, Data Platform", [PY, R("Apache Spark", r"\bSpark\b"), SQL, DK],
  [R("Databricks", r"Databricks", False), R("AWS", r"AWS", False)], "graduate", None, ""),
 ("ml-07", "ml_engineer", "partial", "Junior ML Engineer (GCP)", [PY, R("Google Cloud Vertex AI", r"Vertex"), DK, R("TensorFlow", r"TensorFlow")],
  [R("Kubeflow", r"Kubeflow", False), R("MLflow", r"MLflow", False)], "junior", None, ""),
 ("ml-08", "ml_engineer", "misfit", "Senior Machine Learning Engineer", [PY, PT, R("Kubernetes", r"Kubernetes"), R("distributed training", r"distributed training"), R("mentoring engineers", r"mentor")],
  [R("Terraform", r"Terraform", False)], "senior", 6, "You will have 6+ years of experience shipping ML systems."),
 ("ml-09", "ml_engineer", "misfit", "Staff ML Platform Engineer", [R("Go", r"\bGo\b"), R("Kubernetes", r"Kubernetes"), R("Terraform", r"Terraform"), PY],
  [R("Ray", r"\bRay\b", False)], "senior", 8, "8+ years of experience required."),
 ("ml-10", "ml_engineer", "misfit", "Junior Java Backend Developer", [R("Java", r"\bJava\b"), R("Spring Boot", r"Spring"), R("Kafka", r"Kafka"), SQL],
  [R("Microservices", r"microservice", False)], "junior", None, ""),
 ("ml-11", "ml_engineer", "misfit", "Junior Data Analyst", [R("Tableau", r"Tableau"), R("Excel", r"Excel"), R("Power BI", r"Power BI"), SQL],
  [R("Looker", r"Looker", False)], "junior", None, ""),
 ("ml-12", "ml_engineer", "fit", "Graduate ML Engineer (no sponsorship)", [PY, PT, DK, SQL],
  [R("MLflow", r"MLflow", False)], "graduate", None, "Unfortunately we are unable to offer visa sponsorship for this role."),
 ("ml-13", "ml_engineer", "fit", "Junior AI Engineer (settled status)", [PY, PT, DK, SQL],
  [R("FastAPI", r"FastAPI", False)], "junior", None, "Candidates must have permanent right to work in the UK."),
 ("ml-14", "ml_engineer", "partial", "Junior Data Scientist", [PY, SQL, SK, R("A/B testing", r"A/B")],
  [R("Tableau", r"Tableau", False), R("XGBoost", r"XGBoost", False)], "junior", None, ""),
 ("ml-15", "ml_engineer", "misfit", "ML Engineer, Embedded C++", [R("C++", r"C\+\+"), R("embedded systems", r"embedded"), R("RTOS", r"RTOS"), PY],
  [R("CUDA", r"CUDA", False)], "mid", 4, "4 years of experience."),
 ("ds-01", "data_scientist", "fit", "Junior Data Scientist", [PY, SQL, SK, R("hypothesis testing", r"hypothesis testing")],
  [R("XGBoost", r"XGBoost", False), R("Tableau", r"Tableau", False), R("A/B testing", r"A/B", False)], "junior", None, ""),
 ("ds-02", "data_scientist", "fit", "Graduate Data Scientist, Experimentation", [PY, R("A/B testing", r"A/B"), SQL, R("pandas", r"pandas")],
  [R("R", r"\bR\b", False), R("Snowflake", r"Snowflake", False)], "graduate", None, ""),
 ("ds-03", "data_scientist", "fit", "Associate Data Scientist, Forecasting", [PY, R("time-series forecasting", r"forecasting"), SQL, R("stakeholder communication", r"stakeholder", False)],
  [R("dbt", r"\bdbt\b", False), R("Power BI", r"Power BI", False)], "associate", 2, "2 years of experience."),
 ("ds-04", "data_scientist", "partial", "Junior Data Scientist, Big Data", [PY, SQL, SK, R("Apache Spark", r"\bSpark\b")],
  [DK, R("Tableau", r"Tableau", False), R("Airflow", r"Airflow", False)], "junior", None, ""),
 ("ds-05", "data_scientist", "partial", "Associate Data Scientist", [PY, R("R", r"\bR\b"), DK, SQL],
  [R("MLflow", r"MLflow", False), R("XGBoost", r"XGBoost", False)], "associate", None, ""),
 ("ds-06", "data_scientist", "misfit", "Junior ML Engineer, Deep Learning", [PT, DK, R("Kubernetes", r"Kubernetes"), R("CUDA", r"CUDA")],
  [R("MLflow", r"MLflow", False)], "junior", None, ""),
 ("ds-07", "data_scientist", "misfit", "Senior Data Scientist", [PY, SQL, R("leading a team", r"led a team"), R("causal inference at scale", r"causal inference")],
  [R("Bayesian methods", r"Bayesian", False)], "senior", 5, "5+ years of experience."),
 ("ds-08", "data_scientist", "misfit", "Junior Frontend Developer", [R("React", r"React"), R("TypeScript", r"TypeScript"), R("CSS", r"\bCSS\b"), R("HTML", r"HTML")],
  [R("Next.js", r"Next\.js", False)], "junior", None, ""),
 ("ds-09", "data_scientist", "misfit", "Junior ML Engineer", [PY, PT, DK, SQL],
  [R("FastAPI", r"FastAPI", False), R("AWS", r"AWS", False)], "junior", None, ""),
 ("ds-10", "data_scientist", "misfit", "Graduate NLP Engineer", [PY, R("Hugging Face transformers", r"Hugging Face"), PT, R("LLM fine-tuning", r"fine-tun")],
  [R("RAG", r"RAG", False)], "graduate", None, ""),
]

# expected chance overrides for the rule tests
EXPECT_CHANCE = {"ml-12": "high", "ml-13": "low", "ml-08": "low", "ds-07": "low"}


def build():
    """-> list of dicts with the JD text and its gold parse (used by the mock LLM)."""
    out = []
    for pid, resume, band, title, must, nice, sen, yrs, extra in PAIRS:
        out.append(dict(id=pid, resume=resume, band=band, text=jd(title, must, nice, extra),
                        must=must, nice=nice, seniority=sen, years=yrs))
    return out
