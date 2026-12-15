{{/*
Prefix of every resource name. 40 characters leave room for the suffixes:
CloudNativePG limits a cluster name to 50 characters.
*/}}
{{- define "squadopt.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 40 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 40 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "squadopt.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "squadopt.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "squadopt.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "squadopt.backendImage" -}}
{{ .Values.backend.image.repository }}:{{ .Values.backend.image.tag | default .Chart.AppVersion }}
{{- end -}}

{{- define "squadopt.frontendImage" -}}
{{ .Values.frontend.image.repository }}:{{ .Values.frontend.image.tag | default .Chart.AppVersion }}
{{- end -}}

{{- define "squadopt.postgresqlName" -}}
{{ include "squadopt.fullname" . }}-postgresql
{{- end -}}

{{/*
No runAsUser: both images set a numeric non-root USER.
*/}}
{{- define "squadopt.containerSecurityContext" -}}
runAsNonRoot: true
allowPrivilegeEscalation: false
capabilities:
  drop: [ALL]
{{- end -}}

{{/*
The settings every container of the backend image needs to load, whether it
serves the API or migrates the database.
*/}}
{{- define "squadopt.backendSecretEnv" -}}
- name: JWT_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ .Values.jwt.existingSecret }}
      key: JWT_SECRET
{{- if .Values.postgresql.enabled }}
{{- /* Not the secret's own `uri` key: SQLAlchemy would pick psycopg2 for its
postgresql:// scheme. The password CloudNativePG generates is alphanumeric, so it
needs no URL encoding. */}}
{{- range $name, $key := dict "DB_USERNAME" "username" "DB_PASSWORD" "password" "DB_HOST" "host" "DB_PORT" "port" "DB_NAME" "dbname" }}
- name: {{ $name }}
  valueFrom:
    secretKeyRef:
      name: {{ include "squadopt.postgresqlName" $ }}-app
      key: {{ $key }}
{{- end }}
- name: DATABASE_URL
  value: postgresql+psycopg://$(DB_USERNAME):$(DB_PASSWORD)@$(DB_HOST):$(DB_PORT)/$(DB_NAME)
{{- else }}
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ .Values.database.existingSecret }}
      key: DATABASE_URL
{{- end }}
{{- end -}}
