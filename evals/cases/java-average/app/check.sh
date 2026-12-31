set -e
rm -rf out && mkdir out
javac -d out $(find src checks -name "*.java")
for name in ${@:-$(ls checks | sed -n 's/Check.java//p')}; do java -ea -cp out "checks.${name%Check}Check"; echo "$name: 1 passed"; done
