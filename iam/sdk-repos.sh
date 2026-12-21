# Sourced by the iam/*.sh scripts: the SDK repositories, and what each one's `sdk-metadata` environment allows.
#
# repository  sdk id  deployment rule ("<type>:<pattern>", comma-separated), or "-" while the release has no
# workflow yet: then the environment exists with nothing allowed, so no run can enter it. Give such a
# repository its rule here when its release workflow lands, then re-run create-environments.sh.
# shellcheck shell=bash disable=SC2034
ORG=bugsee
ENVIRONMENT=sdk-metadata
SDK_REPOS=(
  "bugsee-android android branch:release"
  "bugsee-cocoa ios branch:release"
  "bugsee-kotlin-multiplatform kmp branch:release"
  "bugsee-flutter flutter tag:v*"
  "bugsee-react-native react_native branch:main"
  "bugsee-javascript javascript branch:main"
  "bugsee-rust rust -"
  "bugsee-unity unity -"
  "bugsee-capacitor capacitor -"
  "bugsee-cordova cordova -"
  "bugsee-dotnet dotnet -"
)
