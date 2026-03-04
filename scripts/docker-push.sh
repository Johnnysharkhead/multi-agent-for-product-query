#!/usr/bin/env bash
BASE=$(git rev-parse --show-toplevel) # Get the root of the git repository

SCRIPT_NAME=$(basename "${0}")

# --- Argument Parsing ---
# Usage: ./script.sh <docker_full_image_name> <dockerfile_context_path> <env_file_path> <version_variable_name>
DOCKER_FULL_IMAGE_NAME="$1"       # e.g., myregistry.com/my/image-name
DOCKERFILE_CONTEXT_PATH="$2"      # e.g., "$BASE/docker/my-image"
ENV_FILE_PATH="$3"                # e.g., "$BASE/config/.env"
VERSION_VARIABLE_NAME="$4"        # e.g., VLLM_IMAGE_VERSION
DOCKER_BUILD_CMD_DIR="$5"        # e.g., VLLM_IMAGE_VERSION

# Check if all required arguments are provided
if [ -z "$DOCKER_FULL_IMAGE_NAME" ] || \
   [ -z "$DOCKERFILE_CONTEXT_PATH" ] || \
   [ -z "$ENV_FILE_PATH" ] || \
   [ -z "$VERSION_VARIABLE_NAME" ]; then
  echo "Usage: ${SCRIPT_NAME} <docker_full_image_name> <dockerfile_context_path> <env_file_path> <version_variable_name>"
  echo "Example: ${SCRIPT_NAME} \"docker-prod.se.axis.com/com/axis/bizz/user-services/ai-test\" \"\$BASE/docker/ai-test\" \"\$BASE/config/ai-audio/.env\" \"AI_TEST_IMAGE_VERSION\""
  exit 1
fi

if [ -z "$DOCKER_BUILD_CMD_DIR" ]; then
  DOCKER_BUILD_CMD_DIR="$DOCKERFILE_CONTEXT_PATH"
fi

# --- Determine Current Version ---
CURRENT_VERSION=""

# Check if the .env file exists and contains the version variable
if [ -f "$ENV_FILE_PATH" ]; then
  # Use grep to find the line, and cut/awk to extract the value
  # We look for lines starting with 'export VAR_NAME=' or just 'VAR_NAME='
  VERSION_LINE=$(grep -E "^(export )?${VERSION_VARIABLE_NAME}=" "$ENV_FILE_PATH" | head -n 1)
  if [ -n "$VERSION_LINE" ]; then
    CURRENT_VERSION=$(echo "$VERSION_LINE" | sed -E "s/^(export )?${VERSION_VARIABLE_NAME}=//")
  fi
fi

# If CURRENT_VERSION is still empty, initialize it
if [ -z "$CURRENT_VERSION" ]; then
  CURRENT_VERSION="1.0.0"
  echo "$SCRIPT_NAME: ${VERSION_VARIABLE_NAME} not found in ${ENV_FILE_PATH}. Initializing with ${CURRENT_VERSION}."
  # Add the version to the .env file on a NEW LINE, ensuring it's exported.
  # This makes it ready for future reads and edits by this script.
  echo -e "\nexport ${VERSION_VARIABLE_NAME}=${CURRENT_VERSION}" >> "$ENV_FILE_PATH"
  # Also export it in the current shell session immediately for this script's execution
  export "${VERSION_VARIABLE_NAME}"="${CURRENT_VERSION}"
else
  echo "$SCRIPT_NAME: Found ${VERSION_VARIABLE_NAME}=${CURRENT_VERSION} in ${ENV_FILE_PATH}."
fi

# --- Bump the Version ---
# This assumes a semantic versioning format (X.Y.Z) and increments the last number.
# If you have a different versioning scheme, adjust this awk command.
NEW_VERSION=$(echo "$CURRENT_VERSION" | awk -F. '{$NF = $NF + 1;} 1' OFS=.)
echo "$SCRIPT_NAME: New version will be ${NEW_VERSION}"


echo "$SCRIPT_NAME: Building and pushing Docker image ${DOCKER_FULL_IMAGE_NAME}:${NEW_VERSION}"

echo "$SCRIPT_NAME: Docker login"
# Assume the registry part is extracted from DOCKER_FULL_IMAGE_NAME
# For example, if DOCKER_FULL_IMAGE_NAME is "myregistry.com/org/image",
# then the registry to login to is "myregistry.com"
LOGIN_REGISTRY=$(echo "$DOCKER_FULL_IMAGE_NAME" | cut -d'/' -f1)
docker login "$LOGIN_REGISTRY"

echo "$SCRIPT_NAME: Moving to dir $DOCKER_BUILD_CMD_DIR"
pushd "$DOCKER_BUILD_CMD_DIR" || exit
echo "$SCRIPT_NAME: Building Docker image with new version ${NEW_VERSION}"
docker build -t "${DOCKER_FULL_IMAGE_NAME}:${NEW_VERSION}" -f "${DOCKERFILE_CONTEXT_PATH}/Dockerfile" .
if [ $? -gt 0 ]; then
  echo "$SCRIPT_NAME: Failed to build Docker image"
  exit 1
fi

echo "$SCRIPT_NAME: Tagging Docker image with latest"
docker tag "${DOCKER_FULL_IMAGE_NAME}:${NEW_VERSION}" "${DOCKER_FULL_IMAGE_NAME}:latest"

echo "$SCRIPT_NAME: Pushing Docker image to ${DOCKER_FULL_IMAGE_NAME}:${NEW_VERSION} and ${DOCKER_FULL_IMAGE_NAME}:latest"
docker push "${DOCKER_FULL_IMAGE_NAME}:${NEW_VERSION}"
if [ $? -gt 0 ]; then
  echo "$SCRIPT_NAME: Failed to push versioned Docker image"
  exit 1
fi

docker push "${DOCKER_FULL_IMAGE_NAME}:latest"
if [ $? -gt 0 ]; then
  echo "$SCRIPT_NAME: Failed to push latest Docker image"
  exit 1
fi
popd || exit

# --- Overwrite the version in the .env file ---
# This sed command attempts to replace a line containing the version variable,
# ensuring it's prefixed with 'export'.
# It handles cases where the line might or might not have 'export' initially.
if [ -f "$ENV_FILE_PATH" ]; then
  # Check if the variable already exists to avoid adding duplicates or issues with sed.
  if grep -q -E "^(export )?${VERSION_VARIABLE_NAME}=" "$ENV_FILE_PATH"; then
    sed -i -E "s/^(export )?${VERSION_VARIABLE_NAME}=.*/export ${VERSION_VARIABLE_NAME}=${NEW_VERSION}/" "$ENV_FILE_PATH"
  else
    # If the variable doesn't exist but the file does, append it.
    echo -e "\nexport ${VERSION_VARIABLE_NAME}=${NEW_VERSION}" >> "$ENV_FILE_PATH"
  fi
else
  # If the .env file itself didn't exist, create it and add the variable
  echo "export ${VERSION_VARIABLE_NAME}=${NEW_VERSION}" > "$ENV_FILE_PATH"
fi


echo "$SCRIPT_NAME: Updated ${VERSION_VARIABLE_NAME} in ${ENV_FILE_PATH} to ${NEW_VERSION}"

echo "$SCRIPT_NAME: Done"