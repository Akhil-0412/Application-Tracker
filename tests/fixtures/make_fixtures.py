"""Builds the two synthetic resumes (fake person, fake contacts). Run: python make_fixtures.py"""
from pathlib import Path

HERE = Path(__file__).parent

ML = """Priya Raman
priya.raman@example.com | +44 7700 900123 | 14 Mill Lane, Sheffield S10 2TN | linkedin.com/in/priyaraman | github.com/priyaraman
Machine Learning Engineer with 2 years of experience shipping NLP and computer vision models to production.
EXPERIENCE
ML Engineer, Brightwave Analytics (Sheffield) | Jul 2024 - Present
- Fine-tuned Hugging Face transformers for document classification, lifting F1 from 0.71 to 0.86.
- Built a RAG pipeline using FAISS and an LLM, with an offline evaluation harness for answer quality.
- Served models behind FastAPI services packaged in Docker and deployed on AWS SageMaker.
- Tracked experiments with MLflow and automated tests and builds with GitHub Actions.
Junior Data Engineer (placement), Northfield Retail | Jul 2023 - Jun 2024
- Wrote SQL and Python ETL jobs processing 2M rows per day; reviewed code through Git pull requests.
PROJECTS
Defect detector: trained a YOLO object detection model in PyTorch on 8k images, reaching 0.82 mAP.
Churn model: compared scikit-learn gradient boosting and logistic regression on customer data.
EDUCATION
MSc Artificial Intelligence, University of Sheffield, 2024 (Distinction)
BSc Computer Science, University of Leeds, 2023 (First)
SKILLS
Python, PyTorch, scikit-learn, Hugging Face, FastAPI, Docker, AWS SageMaker, MLflow, SQL, Git, GitHub Actions, FAISS, YOLO
"""

DS = {
    "head": ["Daniel Okafor", "daniel.okafor@example.com | 07700 900456 | 3 Park Road, Leeds LS6 1AB | linkedin.com/in/dokafor",
             "Data Scientist with 2 years of experience in experimentation, forecasting and stakeholder reporting."],
    "left": """EXPERIENCE
Data Scientist, Calder Insurance (Leeds) | Aug 2024 - Present
- Designed and analysed A/B tests on pricing pages; applied hypothesis testing and reported lift to stakeholders.
- Built time-series forecasting models in Python with Prophet, cutting forecast error by 18%.
- Wrote SQL on Snowflake and modelled data with dbt; trained XGBoost and scikit-learn models for claims triage.
- Built Tableau and Power BI dashboards used weekly by the pricing team.
Data Analyst (placement), Harbour Logistics | Jul 2023 - Jun 2024
- Cleaned and joined datasets with pandas; automated reporting in R.""",
    "right": """EDUCATION
MSc Data Science, University of Leeds, 2024 (Merit)
BSc Mathematics, University of Manchester, 2023 (2:1)
SKILLS
Python, pandas, SQL, scikit-learn, XGBoost, R, Prophet, A/B testing, hypothesis testing, Tableau, Power BI, Snowflake, dbt
PROJECTS
Bike demand forecast: gradient boosting versus Prophet on 3 years of data.
Causal study of a loyalty scheme using difference-in-differences.""",
}


def main():
    import docx
    d = docx.Document()
    for line in ML.strip().splitlines():
        d.add_paragraph(line)
    d.save(HERE / "ml_engineer.docx")

    import pymupdf as fitz
    doc = fitz.open()
    page = doc.new_page()
    page.insert_textbox(fitz.Rect(40, 30, 555, 110), "\n".join(DS["head"]), fontsize=9)
    page.insert_textbox(fitz.Rect(40, 120, 300, 800), DS["left"], fontsize=9)
    page.insert_textbox(fitz.Rect(320, 120, 555, 800), DS["right"], fontsize=9)
    doc.save(HERE / "data_scientist.pdf")


if __name__ == "__main__":
    main()
