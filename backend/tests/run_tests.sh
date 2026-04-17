#!/bin/bash
set -euo pipefail

#
# Run all backend tests.
#
# Usage:
#   ./backend/tests/run_tests.sh              # run all tests
#   ./backend/tests/run_tests.sh --unit       # unit tests only (no AWS)
#   ./backend/tests/run_tests.sh --integration # integration tests only (needs AWS)
#   ./backend/tests/run_tests.sh --verbose    # verbose output
#

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"

cd "$PROJECT_DIR"

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[0;33m'
NC='\033[0m'

VERBOSE=""
MODE="all"

for arg in "$@"; do
    case $arg in
        --verbose|-v)
            VERBOSE="-v"
            ;;
        --unit)
            MODE="unit"
            ;;
        --integration)
            MODE="integration"
            ;;
    esac
done

# Unit tests (no AWS needed, uses mocks)
UNIT_TESTS=(
    "backend/tests/test_security.py"
    "backend/tests/test_images.py"
)

# Integration tests (needs AWS credentials)
INTEGRATION_TESTS=(
    "backend/tests/test_conversations.py"
)

run_suite() {
    local label=$1
    shift
    local tests=("$@")

    echo -e "\n${GREEN}=== $label ===${NC}\n"
    if python -m pytest "${tests[@]}" $VERBOSE; then
        echo -e "\n${GREEN}$label: PASSED${NC}"
        return 0
    else
        echo -e "\n${RED}$label: FAILED${NC}"
        return 1
    fi
}

FAILED=0

case $MODE in
    unit)
        run_suite "Unit Tests" "${UNIT_TESTS[@]}" || FAILED=1
        ;;
    integration)
        if ! aws sts get-caller-identity >/dev/null 2>&1; then
            echo -e "${YELLOW}Skipping integration tests: no AWS credentials${NC}"
        else
            run_suite "Integration Tests" "${INTEGRATION_TESTS[@]}" || FAILED=1
        fi
        ;;
    all)
        run_suite "Unit Tests" "${UNIT_TESTS[@]}" || FAILED=1

        if aws sts get-caller-identity >/dev/null 2>&1; then
            run_suite "Integration Tests" "${INTEGRATION_TESTS[@]}" || FAILED=1
        else
            echo -e "\n${YELLOW}Skipping integration tests: no AWS credentials${NC}"
        fi
        ;;
esac

echo ""
if [ $FAILED -eq 0 ]; then
    echo -e "${GREEN}All test suites passed.${NC}"
else
    echo -e "${RED}Some tests failed.${NC}"
    exit 1
fi
