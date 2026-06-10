"""Standard event name constants to keep audit logs consistent across domains."""

# Workflow lifecycle
JOB_START = "job_start"
JOB_COMPLETE = "job_complete"
JOB_ABORTED = "job_aborted"
STEP_START = "step_start"
STEP_COMPLETE = "step_complete"
STEP_FAILED = "step_failed"

# Safety
KILL_SWITCH_ACTIVE = "kill_switch_active"
KILL_SWITCH_CLEAR = "kill_switch_clear"
FAIL_CLOSED = "fail_closed"

# Validation
INPUT_VALID = "input_validation_passed"
INPUT_INVALID = "input_validation_failed"
OUTPUT_VALID = "output_validation_passed"
OUTPUT_INVALID = "output_validation_failed"

# Persistence
INPUT_SAVED = "input_saved"
OUTPUT_SAVED = "output_saved"
ARTIFACT_WRITTEN = "artifact_written"

# Agent
AGENT_CALLED = "agent_called"
AGENT_RETURNED = "agent_returned"
AGENT_ERROR = "agent_error"
