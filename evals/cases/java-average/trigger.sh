set -e
out=$(mktemp -d)
javac -d "$out" $(find src -name "*.java") "$(dirname "$0")/Trigger.java"
java -cp "$out" Trigger
rm -rf "$out"
