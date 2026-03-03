#!/usr/bin/env bash
BASE=$(git rev-parse --show-toplevel)
SCRIPT_NAME=$(basename ${0})
PARENT_DIR="$(dirname "${BASE}")"

DEFAULT_NAMESPACE="infosys-ai-1"
APP_NAME="ai-pia-agent"
OPERATION="$2"

if ! (kubectl config current-context &>/dev/null); then
  echo "$SCRIPT_NAME: Not logged in to the cluster, login and retry"
  exit 1
fi

FLUX_CD_DEPLOYMENT="false"
ENV="lab"
OUTPUT_DIR="$BASE/out"
CURRENT_CLUSTER=$(kubectl config current-context)

if [ "$CURRENT_CLUSTER" != "it" ]; then
  echo "$SCRIPT_NAME: Not logged in to the correct cluster. You try to affect cluster 'it' but you are logged in to cluster $CURRENT_CLUSTER"
  exit 1
fi

help_message() {
  echo "Usage: $SCRIPT_NAME <apply>"
  echo ""
  echo "Example:"
  echo "  $SCRIPT_NAME apply"
  exit 1
}

source "$BASE/deployment/.env" || true

# common: Processes Kubernetes YAML files, substituting environment variables.
common() {
  echo "Processing Kubernetes configurations from: $BASE"
  echo "Output directory: $OUTPUT_DIR"

  # Clean and create output directory
  rm -rf "$OUTPUT_DIR"
  mkdir -p "$OUTPUT_DIR" || { echo "$SCRIPT_NAME: Error: Could not create output directory $OUTPUT_DIR"; exit 1; }

  local FILE
  local FILENAME
  local FILES_PROCESSED=0

  # Iterate over all YAML files in the specified K8S_DIR
  for FILE in "$BASE"/*.yaml; do
    if [[ -f "$FILE" ]]; then
      FILENAME=$(basename "$FILE")
      local OUTPUT_FILE="$OUTPUT_DIR/${FILENAME}"
        # Process non-secret files as before
      if envsubst < "$FILE" > "$OUTPUT_FILE"; then
        echo "Processed $FILE -> $OUTPUT_FILE"
        FILES_PROCESSED=$((FILES_PROCESSED + 1))
      else
        echo "$SCRIPT_NAME: Warning: Failed to process $FILE. Skipping."
      fi
    fi
  done

  if [ "$FILES_PROCESSED" -eq 0 ]; then
    echo "$SCRIPT_NAME: No YAML files found or processed in $K8S_DIR."
    exit 1
  fi
}

apply() {
  echo "--- Deployment Preparation ---"
  echo "Kubernetes configurations for '$APP_NAME' have been processed into '$OUTPUT_DIR'."
  echo "Using fluxcd deployment value: $FLUX_CD_DEPLOYMENT can be set to true by the flag --fluxcd"
  kubectl apply -f "$OUTPUT_DIR" --wait=true -n "${NAMESPACE}"
}

if [ "$OPERATION" = "apply" ]; then
  apply
else
  echo "$SCRIPT_NAME: Invalid operation: $OPERATION"
  help_message
fi
