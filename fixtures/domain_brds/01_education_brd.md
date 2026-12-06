# EduTrack Enterprise Learning Management System — Student Assessment & Grading BRD
**Version:** 2.4.0  
**Domain:** Higher Education / EdTech  
**Classification:** Confidential Internal

---

## 1. Executive Summary & Scope
EduTrack provides online examination, automated rubric evaluation, and transcript auditing for accredited universities. This specification covers automated continuous assessment, retake constraints, and grade boundaries for the Fall 2026 academic semester.

## 2. Business Requirements

### BR-EDU-01: Proctored Exam Submission Time Enforcement (Mandatory)
The system must automatically freeze student answer sheets and reject subsequent submissions once the exam countdown reaches 00:00:00. Any answer payload submitted after the server-authoritative timer deadline must be marked with status `REJECTED_LATE` and a latency audit log entry.
- **Source Section:** 2.1 Academic Integrity
- **Boundary:** Submissions received <= 500ms past deadline due to clock jitter may be queued for manual proctor review, but will not be auto-graded.

### BR-EDU-02: Weighted Grade Calculation and Rounding (Mandatory)
Final course percentage must be calculated as: `(Assignment_Avg * 0.40) + (Midterm * 0.25) + (Final_Exam * 0.35)`. The calculated grade must round to two decimal places using banker's rounding (round half to even). A grade of 89.50% or above shall be awarded an 'A' grade.
- **Source Section:** 2.2 Grading Scale
- **Boundary:** If a student scores exactly 89.499%, the grade remains 'B+'.

### BR-EDU-03: Retake Eligibility Constraints (Mandatory)
A student is eligible for an exam retake strictly if their initial grade is below 60.00% and they have fewer than 2 unexcused absences. The retake score shall be capped at a maximum of 75.00%.
- **Source Section:** 2.3 Remediation Policy

### BR-EDU-04: Peer Review Assignment Rubric (Optional)
The system should allow students to submit peer reviews if the instructor enables peer evaluation. Reviews should be constructive and provide helpful qualitative commentary.
- **Source Section:** 2.4 Collaborative Learning
- **Ambiguity Notice:** Contains subjective criteria ("constructive", "helpful") without measurable rubric scoring anchors.
