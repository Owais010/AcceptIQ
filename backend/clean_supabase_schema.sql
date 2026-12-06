CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY);

CREATE TABLE joboutbox (
	id UUID NOT NULL, 
	kind VARCHAR(100) NOT NULL, 
	idempotency_key VARCHAR(255) NOT NULL, 
	payload JSON NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	attempts INTEGER NOT NULL, 
	max_attempts INTEGER NOT NULL, 
	lease_until TIMESTAMP WITH TIME ZONE, 
	locked_by VARCHAR(100), 
	last_error TEXT, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_joboutbox_lease_until ON joboutbox (lease_until);

CREATE UNIQUE INDEX ix_joboutbox_idempotency_key ON joboutbox (idempotency_key);

CREATE INDEX ix_joboutbox_status ON joboutbox (status);

CREATE INDEX ix_joboutbox_kind ON joboutbox (kind);

CREATE TABLE ratebucket (
	key VARCHAR(64) NOT NULL, 
	count INTEGER NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (key)
);

CREATE TABLE "user" (
	email VARCHAR(255) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	is_superuser BOOLEAN NOT NULL, 
	full_name VARCHAR(255), 
	id UUID NOT NULL, 
	hashed_password VARCHAR, 
	supabase_uid VARCHAR(100), 
	created_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_user_email ON "user" (email);

CREATE UNIQUE INDEX ix_user_supabase_uid ON "user" (supabase_uid);

CREATE TABLE item (
	title VARCHAR(255) NOT NULL, 
	description VARCHAR(255), 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE, 
	owner_id UUID NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(owner_id) REFERENCES "user" (id) ON DELETE CASCADE
);

CREATE TABLE organization (
	id UUID NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	owner_id UUID, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(owner_id) REFERENCES "user" (id)
);

CREATE INDEX ix_organization_owner_id ON organization (owner_id);

CREATE TABLE websession (
	id UUID NOT NULL, 
	user_id UUID NOT NULL, 
	token_hash VARCHAR(64) NOT NULL, 
	csrf_hash VARCHAR(64) NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	revoked BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES "user" (id)
);

CREATE UNIQUE INDEX ix_websession_token_hash ON websession (token_hash);

CREATE INDEX ix_websession_user_id ON websession (user_id);

CREATE TABLE membership (
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	user_id UUID NOT NULL, 
	is_admin BOOLEAN NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (organization_id, user_id), 
	FOREIGN KEY(organization_id) REFERENCES organization (id), 
	FOREIGN KEY(user_id) REFERENCES "user" (id)
);

CREATE INDEX ix_membership_organization_id ON membership (organization_id);

CREATE INDEX ix_membership_user_id ON membership (user_id);

CREATE TABLE project (
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	key VARCHAR(20) NOT NULL, 
	description VARCHAR(1000) NOT NULL, 
	staging_origin VARCHAR(300) NOT NULL, 
	backend_signing_secret VARCHAR(128), 
	webhook_secret VARCHAR(128), 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (organization_id, key), 
	FOREIGN KEY(organization_id) REFERENCES organization (id)
);

CREATE INDEX ix_project_organization_id ON project (organization_id);

CREATE TABLE actiontoken (
	id UUID NOT NULL, 
	token_hash VARCHAR(64) NOT NULL, 
	kind VARCHAR(20) NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	organization_id UUID, 
	project_id UUID, 
	roles JSON NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	consumed BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organization (id), 
	FOREIGN KEY(project_id) REFERENCES project (id)
);

CREATE UNIQUE INDEX ix_actiontoken_token_hash ON actiontoken (token_hash);

CREATE TABLE auditevent (
	id UUID NOT NULL, 
	organization_id UUID, 
	project_id UUID, 
	actor_id UUID, 
	action VARCHAR(100) NOT NULL, 
	object_id VARCHAR(100) NOT NULL, 
	details JSON NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organization (id), 
	FOREIGN KEY(project_id) REFERENCES project (id), 
	FOREIGN KEY(actor_id) REFERENCES "user" (id)
);

CREATE INDEX ix_auditevent_project_id ON auditevent (project_id);

CREATE INDEX ix_auditevent_organization_id ON auditevent (organization_id);

CREATE TABLE document (
	id UUID NOT NULL, 
	project_id UUID NOT NULL, 
	filename VARCHAR(255) NOT NULL, 
	content_type VARCHAR(100) NOT NULL, 
	file_size INTEGER NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	storage_path VARCHAR(1000) NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	parser_version VARCHAR(100) NOT NULL, 
	page_count INTEGER NOT NULL, 
	extracted_text TEXT, 
	provenance_map JSON, 
	security_flags JSON, 
	error_message VARCHAR(1000), 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES project (id)
);

CREATE INDEX ix_document_sha256 ON document (sha256);

CREATE INDEX ix_document_project_id ON document (project_id);

CREATE TABLE projectrole (
	id UUID NOT NULL, 
	project_id UUID NOT NULL, 
	user_id UUID NOT NULL, 
	role VARCHAR(20) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (project_id, user_id, role), 
	CONSTRAINT project_role_allowed CHECK (role IN ('ba','pm','tester','owner','observer')), 
	FOREIGN KEY(project_id) REFERENCES project (id), 
	FOREIGN KEY(user_id) REFERENCES "user" (id)
);

CREATE INDEX ix_projectrole_user_id ON projectrole (user_id);

CREATE INDEX ix_projectrole_project_id ON projectrole (project_id);

CREATE TABLE acceptancecriterion (
	id UUID NOT NULL, 
	document_id UUID NOT NULL, 
	project_id UUID NOT NULL, 
	key VARCHAR(50) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	criterion_text TEXT NOT NULL, 
	source_location VARCHAR(255) NOT NULL, 
	source_excerpt TEXT NOT NULL, 
	is_mandatory BOOLEAN NOT NULL, 
	ambiguity VARCHAR(50) NOT NULL, 
	missing_details TEXT, 
	status VARCHAR(50) NOT NULL, 
	version_number INTEGER NOT NULL, 
	reviewed_by UUID, 
	reviewed_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(document_id) REFERENCES document (id), 
	FOREIGN KEY(project_id) REFERENCES project (id), 
	FOREIGN KEY(reviewed_by) REFERENCES "user" (id)
);

CREATE INDEX ix_acceptancecriterion_key ON acceptancecriterion (key);

CREATE INDEX ix_acceptancecriterion_document_id ON acceptancecriterion (document_id);

CREATE INDEX ix_acceptancecriterion_project_id ON acceptancecriterion (project_id);

CREATE TABLE documentversion (
	id UUID NOT NULL, 
	document_id UUID NOT NULL, 
	version_number INTEGER NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	is_approved BOOLEAN NOT NULL, 
	approved_by UUID, 
	approved_at TIMESTAMP WITH TIME ZONE, 
	criteria_snapshot JSON, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(document_id) REFERENCES document (id), 
	FOREIGN KEY(approved_by) REFERENCES "user" (id)
);

CREATE INDEX ix_documentversion_document_id ON documentversion (document_id);

CREATE TABLE releasecycle (
	id UUID NOT NULL, 
	project_id UUID NOT NULL, 
	environment VARCHAR(50) NOT NULL, 
	build_id VARCHAR(100) NOT NULL, 
	commit_sha VARCHAR(100) NOT NULL, 
	event_id VARCHAR(150) NOT NULL, 
	source VARCHAR(100) NOT NULL, 
	document_version_id UUID, 
	status VARCHAR(50) NOT NULL, 
	is_demo_fixture BOOLEAN NOT NULL, 
	deadline TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT unique_project_env_build UNIQUE (project_id, environment, build_id), 
	FOREIGN KEY(project_id) REFERENCES project (id), 
	FOREIGN KEY(document_version_id) REFERENCES documentversion (id)
);

CREATE INDEX ix_releasecycle_project_id ON releasecycle (project_id);

CREATE UNIQUE INDEX ix_releasecycle_event_id ON releasecycle (event_id);

CREATE INDEX ix_releasecycle_build_id ON releasecycle (build_id);

CREATE TABLE approvalrecord (
	id UUID NOT NULL, 
	release_id UUID NOT NULL, 
	approver_id UUID NOT NULL, 
	action VARCHAR(50) NOT NULL, 
	statement TEXT NOT NULL, 
	canonical_digest VARCHAR(64) NOT NULL, 
	report_path VARCHAR(1000), 
	version INTEGER NOT NULL, 
	is_demo_fixture BOOLEAN NOT NULL, 
	metrics_snapshot JSON, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(release_id) REFERENCES releasecycle (id), 
	FOREIGN KEY(approver_id) REFERENCES "user" (id)
);

CREATE INDEX ix_approvalrecord_approver_id ON approvalrecord (approver_id);

CREATE INDEX ix_approvalrecord_release_id ON approvalrecord (release_id);

CREATE INDEX ix_approvalrecord_canonical_digest ON approvalrecord (canonical_digest);

CREATE TABLE checklistversion (
	id UUID NOT NULL, 
	release_id UUID NOT NULL, 
	version_number INTEGER NOT NULL, 
	is_published BOOLEAN NOT NULL, 
	published_by UUID, 
	published_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(release_id) REFERENCES releasecycle (id), 
	FOREIGN KEY(published_by) REFERENCES "user" (id)
);

CREATE INDEX ix_checklistversion_release_id ON checklistversion (release_id);

CREATE TABLE reminderdispatch (
	id UUID NOT NULL, 
	release_id UUID NOT NULL, 
	recipient_id UUID NOT NULL, 
	tier VARCHAR(50) NOT NULL, 
	dispatched_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT unique_release_recipient_tier UNIQUE (release_id, recipient_id, tier), 
	FOREIGN KEY(release_id) REFERENCES releasecycle (id), 
	FOREIGN KEY(recipient_id) REFERENCES "user" (id)
);

CREATE INDEX ix_reminderdispatch_release_id ON reminderdispatch (release_id);

CREATE INDEX ix_reminderdispatch_recipient_id ON reminderdispatch (recipient_id);

CREATE TABLE checklistitem (
	id UUID NOT NULL, 
	checklist_version_id UUID NOT NULL, 
	criterion_key VARCHAR(50) NOT NULL, 
	criterion_id UUID, 
	title VARCHAR(255) NOT NULL, 
	purpose TEXT NOT NULL, 
	preconditions TEXT NOT NULL, 
	steps JSON NOT NULL, 
	expected_outcome TEXT NOT NULL, 
	is_mandatory BOOLEAN NOT NULL, 
	min_assurance_level VARCHAR(10) NOT NULL, 
	verification_rule JSON, 
	boundary_case TEXT, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(checklist_version_id) REFERENCES checklistversion (id), 
	FOREIGN KEY(criterion_id) REFERENCES acceptancecriterion (id)
);

CREATE INDEX ix_checklistitem_criterion_key ON checklistitem (criterion_key);

CREATE INDEX ix_checklistitem_checklist_version_id ON checklistitem (checklist_version_id);

CREATE TABLE assignment (
	id UUID NOT NULL, 
	release_id UUID NOT NULL, 
	item_id UUID NOT NULL, 
	tester_id UUID NOT NULL, 
	is_required BOOLEAN NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	notes TEXT, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT unique_release_item_tester UNIQUE (release_id, item_id, tester_id), 
	FOREIGN KEY(release_id) REFERENCES releasecycle (id), 
	FOREIGN KEY(item_id) REFERENCES checklistitem (id), 
	FOREIGN KEY(tester_id) REFERENCES "user" (id)
);

CREATE INDEX ix_assignment_item_id ON assignment (item_id);

CREATE INDEX ix_assignment_tester_id ON assignment (tester_id);

CREATE INDEX ix_assignment_release_id ON assignment (release_id);

CREATE TABLE executionsession (
	id UUID NOT NULL, 
	assignment_id UUID NOT NULL, 
	tester_id UUID NOT NULL, 
	release_id UUID NOT NULL, 
	build_id VARCHAR(100) NOT NULL, 
	token_hash VARCHAR(64) NOT NULL, 
	launch_token_consumed_at TIMESTAMP WITH TIME ZONE, 
	browser_token_hash VARCHAR(64), 
	consent_given BOOLEAN NOT NULL, 
	is_demo_fixture BOOLEAN NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	achieved_assurance_level VARCHAR(10) NOT NULL, 
	verification_status VARCHAR(50) NOT NULL, 
	verification_reason TEXT, 
	started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	completed_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(assignment_id) REFERENCES assignment (id), 
	FOREIGN KEY(tester_id) REFERENCES "user" (id), 
	FOREIGN KEY(release_id) REFERENCES releasecycle (id)
);

CREATE INDEX ix_executionsession_assignment_id ON executionsession (assignment_id);

CREATE INDEX ix_executionsession_browser_token_hash ON executionsession (browser_token_hash);

CREATE INDEX ix_executionsession_release_id ON executionsession (release_id);

CREATE INDEX ix_executionsession_build_id ON executionsession (build_id);

CREATE INDEX ix_executionsession_token_hash ON executionsession (token_hash);

CREATE INDEX ix_executionsession_tester_id ON executionsession (tester_id);

CREATE TABLE evidenceartifact (
	id UUID NOT NULL, 
	session_id UUID NOT NULL, 
	filename VARCHAR(255) NOT NULL, 
	content_type VARCHAR(100) NOT NULL, 
	file_size INTEGER NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	storage_path VARCHAR(1000) NOT NULL, 
	is_reviewed BOOLEAN NOT NULL, 
	reviewed_at TIMESTAMP WITH TIME ZONE, 
	reviewed_by UUID, 
	review_notes TEXT, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(session_id) REFERENCES executionsession (id), 
	FOREIGN KEY(reviewed_by) REFERENCES "user" (id)
);

CREATE INDEX ix_evidenceartifact_session_id ON evidenceartifact (session_id);

CREATE INDEX ix_evidenceartifact_sha256 ON evidenceartifact (sha256);

CREATE TABLE evidenceevent (
	id UUID NOT NULL, 
	session_id UUID NOT NULL, 
	event_id VARCHAR(150) NOT NULL, 
	source VARCHAR(50) NOT NULL, 
	event_type VARCHAR(100) NOT NULL, 
	trust_tier VARCHAR(50) NOT NULL, 
	occurred_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	payload JSON NOT NULL, 
	hash VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(session_id) REFERENCES executionsession (id)
);

CREATE INDEX ix_evidenceevent_session_id ON evidenceevent (session_id);

CREATE UNIQUE INDEX ix_evidenceevent_event_id ON evidenceevent (event_id);

CREATE INDEX ix_evidenceevent_event_type ON evidenceevent (event_type);

CREATE TABLE issuerecord (
	id UUID NOT NULL, 
	release_id UUID NOT NULL, 
	item_id UUID, 
	assignment_id UUID, 
	session_id UUID, 
	reporter_id UUID NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	description TEXT NOT NULL, 
	severity VARCHAR(50) NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	external_system VARCHAR(50) NOT NULL, 
	external_key VARCHAR(100), 
	external_url VARCHAR(500), 
	sync_attempts INTEGER NOT NULL, 
	last_sync_error TEXT, 
	sync_metadata JSON NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(release_id) REFERENCES releasecycle (id), 
	FOREIGN KEY(item_id) REFERENCES checklistitem (id), 
	FOREIGN KEY(assignment_id) REFERENCES assignment (id), 
	FOREIGN KEY(session_id) REFERENCES executionsession (id), 
	FOREIGN KEY(reporter_id) REFERENCES "user" (id)
);

CREATE INDEX ix_issuerecord_release_id ON issuerecord (release_id);

CREATE INDEX ix_issuerecord_reporter_id ON issuerecord (reporter_id);

CREATE INDEX ix_issuerecord_assignment_id ON issuerecord (assignment_id);

CREATE INDEX ix_issuerecord_external_key ON issuerecord (external_key);

CREATE INDEX ix_issuerecord_item_id ON issuerecord (item_id);

CREATE INDEX ix_issuerecord_session_id ON issuerecord (session_id);

INSERT INTO alembic_version (version_num) VALUES ('a1b2c3d4e5f6');