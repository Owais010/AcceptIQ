import pytest
from app.modules.requirements.ai import extract_requirements, AIProviderError

CAMPUSCONNECT_BRD = """# CampusConnect — Business Requirements Document

Project key: CAMPUS  
Version: 1.0  
Status: Draft for business review  
Organization: Nexora Technologies (fictional test workspace)

## 1. Business objective and scope

CampusConnect is a proposed university student portal that allows students to access their own attendance, register for courses, pay fees and view published academic results. Faculty record attendance and authorized university staff publish results. This document contains fictional requirements and test data only.

## 2. Business requirements

The eight mandatory requirements below must be satisfied before business acceptance. The two optional requirements are desirable enhancements and do not block release approval. A reviewer must explicitly approve any change to mandatory classification.

### BR-01 — Student authentication (Mandatory)
A student with valid credentials must be able to sign in. Invalid credentials must not create an authenticated session. After sign-out, protected student pages must require authentication again.

### BR-02 — Student data isolation (Mandatory)
A student must only be able to access their own attendance, fee records and results. Requests for another student's private records must be denied by the server, including requests made by changing a record identifier.

### BR-03 — Attendance calculation (Mandatory)
Attendance percentage must equal attended classes divided by total conducted classes multiplied by 100. A student with 15 attended classes out of 20 must see 75%. If zero classes have been conducted, display Not available instead of dividing by zero.

### BR-04 — Attendance eligibility (Mandatory)
Students with attendance of at least 75% are eligible for examination registration. Students below 75% are ineligible. Exactly 75% must be eligible; 74% must be ineligible.

### BR-05 — Course registration (Mandatory)
A student may register for no more than 6 courses per semester. Registration of a sixth distinct course must succeed when prerequisites and capacity are satisfied. A seventh course or duplicate course registration must be rejected without changing existing registrations.

### BR-06 — Fee payment integrity (Mandatory)
For an outstanding fee of INR 5,000, a successful payment of INR 5,000 must reduce the outstanding balance to zero and create a unique receipt. A failed payment must leave the outstanding balance unchanged and must not create a successful receipt. Retrying the same successful payment reference must not create a second charge or receipt.

### BR-07 — Academic result publication (Mandatory)
Students must not see unpublished academic results. After an authorized staff member publishes results, each student may view only their own published results. Students must not be able to change grades or publication status.

### BR-08 — Attendance editing permissions (Mandatory)
Only authorized faculty assigned to a course may record or edit attendance for that course. A student or unassigned faculty member must be denied. Successful changes must record the actor, timestamp and affected attendance record in the audit history.

### BR-09 — Attendance report export (Optional)
A student should be able to download a PDF attendance report containing their own course names, attendance counts and attendance percentages.

### BR-10 — Notification preferences (Optional)
A student should be able to enable or disable nonessential email reminders. The chosen preference should persist after signing out and back in. Required security notifications must remain enabled.

## 3. Acceptance and evidence policy

Each mandatory requirement must have reviewed, traceable acceptance criteria and assigned test coverage. Boundary conditions and negative cases must be evaluated. Payment and data-isolation claims should use authenticated backend evidence when the integration supports it. Browser screenshots may support visual checks but are not sufficient by themselves to establish server-side security or payment integrity. Failed or untested mandatory requirements block business approval. A human business owner makes the final decision.

## 4. Test environment limitation

This is a document-processing and requirement-management test fixture, not a deployed CampusConnect application. A real or representative CampusConnect staging target is required to execute the above business scenarios. ShopFlow is an unrelated e-commerce staging target and must not be used to claim that these university requirements passed. No real student data or payments are authorized."""

HEALTHCARE_EHR_BRD = """# MediSync EHR — Business Requirements Document
Project key: MEDI
Version: 1.0

## 1. Scope
Cloud-based electronic health record portal for patient charts and lab integration.

## 2. Requirements

### EHR-01 — HIPAA Compliant Patient Record Access (Mandatory)
Healthcare providers must authenticate using multi-factor authentication before accessing electronic protected health information.

### EHR-02 — Lab Result Ingestion (Mandatory)
Incoming HL7 lab messages must be parsed and attached to the patient chart within 30 seconds of receipt.

### EHR-03 — Prescription Drug Interaction Warning (Mandatory)
The prescribing module must trigger a high-severity warning when an ordered medication has a documented severe contraindication with the patient's active medication list.

### EHR-04 — Telehealth Video Integration (Optional)
Patients may join virtual consultation rooms directly from the patient portal without downloading external third-party software.

## 3. Policy
All patient data must remain encrypted at rest."""

LOGISTICS_FLEET_BRD = """# FleetFlow Logistics — Business Requirements Document
Project key: FLEET
Version: 1.0

## 1. Overview
Automated fleet dispatch and real-time cargo tracking system.

## 2. Business Requirements

### FLT-01 — Automated Driver Route Assignment (Mandatory)
The system must assign unallocated delivery orders to the nearest driver with sufficient cargo capacity within 60 seconds.

### FLT-02 — Geofence Arrival Detection (Mandatory)
When a delivery truck enters a 200-meter radius around the warehouse destination, the system must trigger an automatic arrival event.

### FLT-03 — Proof of Delivery Signature Capture (Mandatory)
Drivers must capture a recipient signature or photo proof of delivery before marking an order as delivered.

### FLT-04 — Temperature Threshold Alerts (Mandatory)
Refrigerated cargo telemetry must alert dispatch if cargo temperature exceeds 4 degrees Celsius for more than 15 minutes.

### FLT-05 — Electric Vehicle Eco-Route Suggestion (Optional)
The dispatch console should suggest charging-optimized alternative routes for fleet electric vehicles.

## 3. Disclaimers
Third-party GPS telemetry relies on cellular availability."""

FINTECH_ESCROW_BRD = """# SafeVault Escrow — Business Requirements Document
Project key: VAULT
Version: 1.0

## 1. Scope
Digital multi-currency escrow platform for high-value real estate transactions.

## 2. Requirements

### ESC-01 — Multi-Signature Escrow Release (Mandatory)
Releasing escrow funds exceeding USD 50,000 must require independent cryptographic signatures from both the buyer and the designated escrow officer.

### ESC-02 — Milestone Proof Verification (Mandatory)
Before a release request is submitted, contractor milestone completion documents must be uploaded and verified.

### ESC-03 — Instant Dispute Freeze (Mandatory)
Initiating a formal dispute must immediately freeze all pending disbursements and notify the assigned legal arbiter within 10 seconds.

### ESC-04 — SMS Transaction Alerts (Optional)
Account holders should be able to receive real-time SMS status updates for inbound wire deposits."""

MODIFIED_CAMPUSCONNECT_V11_BRD = CAMPUSCONNECT_BRD.replace(
    "### BR-10 — Notification preferences (Optional)\nA student should be able to enable or disable nonessential email reminders. The chosen preference should persist after signing out and back in. Required security notifications must remain enabled.",
    "### BR-10 — Notification preferences (Optional)\nA student should be able to enable or disable nonessential email reminders. The chosen preference should persist after signing out and back in. Required security notifications must remain enabled.\n\n### BR-11 — Emergency Campus Broadcast (Mandatory)\nThe administrative console must broadcast critical campus emergency alerts via SMS to all active faculty and student profiles within 90 seconds."
)

def test_campusconnect_dynamic_extraction():
    result = extract_requirements(CAMPUSCONNECT_BRD, mode="fixture")
    assert result.mode == "nlp_heuristic"
    assert len(result.criteria) == 10
    
    mandatory_criteria = [c for c in result.criteria if c.is_mandatory]
    optional_criteria = [c for c in result.criteria if not c.is_mandatory]
    assert len(mandatory_criteria) == 8
    assert len(optional_criteria) == 2
    
    keys = [c.key for c in result.criteria]
    assert keys == [f"BR-{i:02d}" for i in range(1, 11)]
    
    # Verify titles
    assert result.criteria[0].title == "Student authentication"
    assert result.criteria[1].title == "Student data isolation"
    assert result.criteria[2].title == "Attendance calculation"
    assert result.criteria[3].title == "Attendance eligibility"
    assert result.criteria[4].title == "Course registration"
    assert result.criteria[5].title == "Fee payment integrity"
    assert result.criteria[6].title == "Academic result publication"
    assert result.criteria[7].title == "Attendance editing permissions"
    assert result.criteria[8].title == "Attendance report export"
    assert result.criteria[9].title == "Notification preferences"
    
    # Provenance guarantee: every excerpt must exist verbatim in source
    for c in result.criteria:
        assert c.source_excerpt in CAMPUSCONNECT_BRD

def test_unseen_domain_1_healthcare_ehr():
    result = extract_requirements(HEALTHCARE_EHR_BRD, mode="fixture")
    assert result.mode == "nlp_heuristic"
    assert len(result.criteria) == 4
    assert sum(1 for c in result.criteria if c.is_mandatory) == 3
    assert sum(1 for c in result.criteria if not c.is_mandatory) == 1
    assert [c.key for c in result.criteria] == ["EHR-01", "EHR-02", "EHR-03", "EHR-04"]
    for c in result.criteria:
        assert c.source_excerpt in HEALTHCARE_EHR_BRD

def test_unseen_domain_2_logistics_fleet():
    result = extract_requirements(LOGISTICS_FLEET_BRD, mode="fixture")
    assert result.mode == "nlp_heuristic"
    assert len(result.criteria) == 5
    assert sum(1 for c in result.criteria if c.is_mandatory) == 4
    assert sum(1 for c in result.criteria if not c.is_mandatory) == 1
    assert [c.key for c in result.criteria] == ["FLT-01", "FLT-02", "FLT-03", "FLT-04", "FLT-05"]
    for c in result.criteria:
        assert c.source_excerpt in LOGISTICS_FLEET_BRD

def test_unseen_domain_3_fintech_escrow():
    result = extract_requirements(FINTECH_ESCROW_BRD, mode="fixture")
    assert result.mode == "nlp_heuristic"
    assert len(result.criteria) == 4
    assert sum(1 for c in result.criteria if c.is_mandatory) == 3
    assert sum(1 for c in result.criteria if not c.is_mandatory) == 1
    assert [c.key for c in result.criteria] == ["ESC-01", "ESC-02", "ESC-03", "ESC-04"]
    for c in result.criteria:
        assert c.source_excerpt in FINTECH_ESCROW_BRD

def test_modified_domain_4_campusconnect_v11():
    result = extract_requirements(MODIFIED_CAMPUSCONNECT_V11_BRD, mode="fixture")
    assert result.mode == "nlp_heuristic"
    assert len(result.criteria) == 11
    assert sum(1 for c in result.criteria if c.is_mandatory) == 9
    assert sum(1 for c in result.criteria if not c.is_mandatory) == 2
    assert [c.key for c in result.criteria] == [f"BR-{i:02d}" for i in range(1, 12)]
    for c in result.criteria:
        assert c.source_excerpt in MODIFIED_CAMPUSCONNECT_V11_BRD

def test_live_ai_mode_strictly_fails_closed():
    # Calling live mode without API keys must raise AIProviderError and never return fixtures
    with pytest.raises(AIProviderError) as exc_info:
        extract_requirements(CAMPUSCONNECT_BRD, mode="live")
    assert "Live AI provider" in str(exc_info.value)
    assert "not configured in environment" in str(exc_info.value)
