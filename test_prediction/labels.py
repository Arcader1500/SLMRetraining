"""Curated diagnostic test and examination taxonomy for Synthea Phase 1.

Maps raw Synthea observations, diagnostic procedures, and imaging studies into
clean, non-leaking clinical test/exam labels (grouped at the clinically ordered
panel/modality level so co-ordered analytes like CBC or BMP are not
double-counted as independent targets).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 1. Observations: explicit panel/test mapping (covers CATEGORY='laboratory'
#    and CATEGORY=NaN where ~90% of Synthea lab panels reside).
# ---------------------------------------------------------------------------
OBS_TO_PANEL: dict[str, str] = {
    # Complete Blood Count (CBC)
    "Hemoglobin [Mass/volume] in Blood": "lab_cbc",
    "Hematocrit [Volume Fraction] of Blood by Automated count": "lab_cbc",
    "Erythrocytes [#/volume] in Blood by Automated count": "lab_cbc",
    "Leukocytes [#/volume] in Blood by Automated count": "lab_cbc",
    "Platelets [#/volume] in Blood by Automated count": "lab_cbc",
    "MCV [Entitic volume] by Automated count": "lab_cbc",
    "MCH [Entitic mass] by Automated count": "lab_cbc",
    "MCHC [Mass/volume] by Automated count": "lab_cbc",
    "Erythrocyte distribution width [Ratio] by Automated count": "lab_cbc",
    "Erythrocyte distribution width [Entitic volume] by Automated count": "lab_cbc",
    "Platelet distribution width [Entitic volume] in Blood by Automated count": "lab_cbc",
    "Platelet mean volume [Entitic volume] in Blood by Automated count": "lab_cbc",
    "Neutrophils [#/volume] in Blood by Automated count": "lab_cbc",
    "Neutrophils/100 leukocytes in Blood by Automated count": "lab_cbc",
    "Lymphocytes [#/volume] in Blood by Automated count": "lab_cbc",
    "Lymphocytes/100 leukocytes in Blood by Automated count": "lab_cbc",
    "Monocytes [#/volume] in Blood by Automated count": "lab_cbc",
    "Monocytes/100 leukocytes in Blood by Automated count": "lab_cbc",
    "Eosinophils [#/volume] in Blood by Automated count": "lab_cbc",
    "Eosinophils/100 leukocytes in Blood by Automated count": "lab_cbc",
    "Basophils [#/volume] in Blood by Automated count": "lab_cbc",
    "Basophils/100 leukocytes in Blood by Automated count": "lab_cbc",
    # Basic Metabolic Panel (BMP) / Electrolytes & Renal
    "Glucose": "lab_bmp",
    "Urea Nitrogen": "lab_bmp",
    "Creatinine": "lab_bmp",
    "Calcium": "lab_bmp",
    "Sodium": "lab_bmp",
    "Potassium": "lab_bmp",
    "Chloride": "lab_bmp",
    "Carbon Dioxide": "lab_bmp",
    "Glucose [Mass/volume] in Serum or Plasma": "lab_bmp",
    "Urea nitrogen [Mass/volume] in Serum or Plasma": "lab_bmp",
    "Creatinine [Mass/volume] in Serum or Plasma": "lab_bmp",
    "Calcium [Mass/volume] in Serum or Plasma": "lab_bmp",
    "Sodium [Moles/volume] in Serum or Plasma": "lab_bmp",
    "Potassium [Moles/volume] in Serum or Plasma": "lab_bmp",
    "Chloride [Moles/volume] in Serum or Plasma": "lab_bmp",
    "Carbon dioxide  total [Moles/volume] in Serum or Plasma": "lab_bmp",
    "Glomerular filtration rate/1.73 sq M.predicted": "lab_bmp",
    # Hepatic / Liver Function Panel (LFTs)
    "Protein [Mass/volume] in Serum or Plasma": "lab_hepatic_panel",
    "Albumin [Mass/volume] in Serum or Plasma": "lab_hepatic_panel",
    "Bilirubin.total [Mass/volume] in Serum or Plasma": "lab_hepatic_panel",
    "Alkaline phosphatase [Enzymatic activity/volume] in Serum or Plasma": "lab_hepatic_panel",
    "Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma": "lab_hepatic_panel",
    "Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma": "lab_hepatic_panel",
    # Lipid Panel
    "Total Cholesterol": "lab_lipid_panel",
    "Triglycerides": "lab_lipid_panel",
    "Low Density Lipoprotein Cholesterol": "lab_lipid_panel",
    "High Density Lipoprotein Cholesterol": "lab_lipid_panel",
    # Glycemic Control
    "Hemoglobin A1c/Hemoglobin.total in Blood": "lab_hba1c",
    # Urinalysis
    "Appearance of Urine": "lab_urinalysis",
    "Odor of Urine": "lab_urinalysis",
    "Clarity of Urine": "lab_urinalysis",
    "Color of Urine": "lab_urinalysis",
    "Glucose [Presence] in Urine by Test strip": "lab_urinalysis",
    "Bilirubin.total [Presence] in Urine by Test strip": "lab_urinalysis",
    "Ketones [Presence] in Urine by Test strip": "lab_urinalysis",
    "Protein [Presence] in Urine by Test strip": "lab_urinalysis",
    "Nitrite [Presence] in Urine by Test strip": "lab_urinalysis",
    "Specific gravity of Urine by Test strip": "lab_urinalysis",
    "pH of Urine by Test strip": "lab_urinalysis",
    "Leukocyte esterase [Presence] in Urine by Test strip": "lab_urinalysis",
    "Hemoglobin [Presence] in Urine by Test strip": "lab_urinalysis",
    # Coagulation (PT / INR / D-dimer)
    "Prothrombin time (PT)": "lab_coagulation",
    "INR in Platelet poor plasma by Coagulation assay": "lab_coagulation",
    "Fibrin D-dimer FEU [Mass/volume] in Platelet poor plasma": "lab_d_dimer",
    # Cardiac / Acute Inflammatory Markers
    "Troponin I.cardiac [Mass/volume] in Serum or Plasma by High sensitivity method": "lab_troponin",
    "Creatine kinase [Enzymatic activity/volume] in Serum or Plasma": "lab_creatine_kinase",
    "C reactive protein [Mass/volume] in Serum or Plasma": "lab_inflammatory",
    "Procalcitonin [Mass/volume] in Serum or Plasma": "lab_procalcitonin",
    "Lactate dehydrogenase [Enzymatic activity/volume] in Serum or Plasma by Lactate to pyruvate reaction": "lab_ldh",
    "Ferritin [Mass/volume] in Serum or Plasma": "lab_ferritin",
}

# ---------------------------------------------------------------------------
# 2. Diagnostic Procedures & Screenings (excludes therapeutic interventions
#    such as oxygen administration, renal dialysis, injections, childbirth).
# ---------------------------------------------------------------------------
PROC_TO_TEST: dict[str, str] = {
    # Imaging ordered via procedures
    "Plain chest X-ray (procedure)": "img_chest_xray",
    "Plain chest X-ray": "img_chest_xray",
    "High resolution computed tomography of chest without contrast (procedure)": "img_chest_ct",
    "Echocardiography (procedure)": "img_echocardiogram",
    "Transthoracic echocardiography": "img_echocardiogram",
    "Transthoracic three dimensional ultrasonography of heart (procedure)": "img_echocardiogram",
    "Mammography (procedure)": "img_mammography",
    "Bone density scan (procedure)": "img_bone_density",
    # Endoscopy / Pulmonary / Sensory / Lab-like procedures
    "Colonoscopy": "exam_colonoscopy",
    "Spirometry (procedure)": "exam_spirometry",
    "Measurement of respiratory function (procedure)": "exam_spirometry",
    "Hearing examination (procedure)": "exam_hearing",
    "Hemoglobin / Hematocrit / Platelet count": "lab_cbc",
    # Cultures & Infectious / STI Screening
    "Throat culture (procedure)": "lab_throat_culture",
    "Urine culture": "lab_urine_culture",
    "Urine protein test": "lab_urinalysis",
    "Urine screening test for diabetes": "lab_urinalysis",
    "Urine screening for glucose": "lab_urinalysis",
    "Skin test for tuberculosis": "lab_tb_screening",
    "Human immunodeficiency virus antigen test": "lab_sti_hiv_panel",
    "Hepatitis B Surface Antigen Measurement": "lab_sti_hiv_panel",
    "Hepatitis C antibody test": "lab_sti_hiv_panel",
    "Syphilis infection test": "lab_sti_hiv_panel",
    "Chlamydia antigen test": "lab_sti_hiv_panel",
    "Gonorrhea infection test": "lab_sti_hiv_panel",
    "Rubella screening": "lab_prenatal_panel",
    "Blood typing  RH typing": "lab_prenatal_panel",
    "Measurement of Varicella-zoster virus antibody": "lab_prenatal_panel",
    "Streptococcus pneumoniae group B antigen test": "lab_prenatal_panel",
    "Cytopathology procedure  preparation of smear  genital source": "exam_cervical_cytology",
    # Prenatal / Obstetric Exams
    "Standard pregnancy test": "lab_pregnancy_test",
    "Ultrasound scan for fetal viability": "img_fetal_ultrasound",
    "Fetal anatomy study": "img_fetal_ultrasound",
    "Evaluation of uterine fundal height": "exam_obstetric",
    "Auscultation of the fetal heart": "exam_obstetric",
    "Alpha-fetoprotein test": "lab_prenatal_panel",
    "Screening for chromosomal aneuploidy in prenatal amniotic fluid": "lab_prenatal_panel",
    # Behavioral / Mental Health / Fall Screenings
    "Depression screening (procedure)": "screen_depression",
    "Depression screening": "screen_depression",
    "Depression screening using Patient Health Questionnaire Two-Item score (procedure)": "screen_depression",
    "Depression screening using Patient Health Questionnaire Nine Item score (procedure)": "screen_depression",
    "Assessment of anxiety (procedure)": "screen_anxiety",
    "Assessment of substance use (procedure)": "screen_substance_use",
    "Assessment using Alcohol Use Disorders Identification Test - Consumption (procedure)": "screen_substance_use",
    "Screening for drug abuse (procedure)": "screen_substance_use",
    "Assessment using Car  Relax  Alone  Forget  Friends  Trouble Screening Test (procedure)": "screen_substance_use",
    "Screening for domestic abuse (procedure)": "screen_social_safety",
    "Assessment using Morse Fall Scale (procedure)": "screen_fall_risk",
}

# ---------------------------------------------------------------------------
# 3. Imaging Studies: (MODALITY_DESCRIPTION, BODYSITE_DESCRIPTION) -> label
# ---------------------------------------------------------------------------
IMAGING_TO_TEST: dict[tuple[str, str], str] = {
    ("Computed Tomography", "Thoracic structure (body structure)"): "img_chest_ct",
    ("Digital Radiography", "Thoracic structure"): "img_chest_xray",
    ("Digital Radiography", "Chest"): "img_chest_xray",
    ("Computed Radiography", "Thoracic structure (body structure)"): "img_chest_xray",
    ("Ultrasound", "thoracic"): "img_thoracic_ultrasound",
    ("Ultrasound", "Thoracic"): "img_thoracic_ultrasound",
    ("Ultrasound", "Heart structure (body structure)"): "img_echocardiogram",
    ("Ultrasound", "Structure of right upper quadrant of abdomen"): "img_abdomen_ultrasound",
    ("Digital Radiography", "Arm"): "img_extremity_xray",
    ("Digital Radiography", "Clavicle"): "img_extremity_xray",
    ("Digital Radiography", "Wrist"): "img_extremity_xray",
    ("Digital Radiography", "Ankle"): "img_extremity_xray",
    ("Digital Radiography", "Knee"): "img_extremity_xray",
    ("Digital Radiography", "Pelvis"): "img_pelvis_xray",
}


def all_curated_labels() -> list[str]:
    """Return sorted list of all curated diagnostic test/exam target labels."""
    labels = (
        set(OBS_TO_PANEL.values())
        | set(PROC_TO_TEST.values())
        | set(IMAGING_TO_TEST.values())
    )
    return sorted(labels)
