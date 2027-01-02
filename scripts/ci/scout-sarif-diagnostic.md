# Diagnostico SARIF incompleto e fail-closed

## Reconciliacao local de 2027-01-01

O identificador rejeitado no run 53054170870 foi identificado por comparacao
exata do hash com IDs ja publicados no SecDB oficial do Alpine, sem enumerar
valores privados: `OVE-20261229-0001` (17 caracteres), SHA-256
`397a95531db433318941516f064ad9870c25f4c9729f7b54aaceb7da87df134d`.
A divulgacao do mantenedor do musl e o SecDB corroboram o namespace OVE e o
pacote musl. A especificacao SARIF nao exige IDs CVE; a restricao era do coletor.
O repositorio publico scout-cli v1.29.0 nao contem o codigo do serializador SARIF.
Nao foi reproduzido localmente o SARIF bruto historico, que foi limpo no runner.

Fontes primarias adicionais:
- [Aviso do mantenedor do musl](https://www.openwall.com/lists/oss-security/2026/12/30/3)
- [SecDB Alpine 3.24 main](https://secdb.alpinelinux.org/v3.24/main.json)
- [APKBUILD musl Alpine 3.24](https://github.com/alpinelinux/aports/blob/3.24-stable/main/musl/APKBUILD)
- [Politica OVE](https://www.openwall.com/ove/)
- [Fontes do Scout](https://docs.docker.com/scout/deep-dive/advisory-db-sources/)

OVEs sao emitidos sem verificar a vulnerabilidade. Por isso, somente o advisory
exato corroborado acima integra PUBLIC_ADVISORIES; nenhum regex generico OVE
nem outro namespace novo e aceito. A catalogacao identifica uma vulnerabilidade,
nao significa FIXED, NOT_AFFECTED ou aceite de risco. O SecDB registra a correcao
em musl 1.2.6-r5; esta alteracao nao atualiza musl nem qualifica novas imagens.

Para esse advisory, o coletor exige pacote musl APK, inventario correspondente e
as mesmas verificacoes de Alpine, arquitetura, versao, binario e APK autenticado.
O achado conserva advisoryId, advisoryNamespace=OVE, aliases=[] e cve=null.
Nenhum alias CVE foi confirmado pelas fontes preservadas; aliases SARIF nao
vazios sao rejeitados. Novos aliases exigem corroboracao publica e revisao do
catalogo, sem inferencia automatica. Severidade desconhecida continua invalida.

Achados HIGH/CRITICAL/UNSPECIFIED exigem decisao explicita do proprietario,
vinculada a advisoryId/namespace/aliases, PURL, pacote/versao, manifest/config,
contexto da origem, fornecedor exato e hash da inspecao protegida. O contrato
CVE e seus hashes preexistentes permanecem inalterados. As 13 decisoes antigas
nao satisfazem nem sao transferidas ao novo advisory. Regras e resultados
duplicados reprovam, inclusive quando a severidade nao e bloqueante.

### Diagnostico schemaVersion 2

Se qualquer regra continuar invalida, nao se produz auditoria valida nem se
avaliam disposicoes. O mesmo scout-diagnostic.json pode preservar, por servico,
ate 64 retainedResults com ID CVE ou o OVE exato, namespace, severidade
enumerada, indices e ate quatro hashes SHA-256 de PURLs previamente validados
no inventario. Nao inclui nomes/versoes arbitrarios, PURLs em claro, aliases
nao confiaveis, mensagens ou caminhos. Nao e um SBOM parcial exportado.

retainedResultsTruncated informa omissao por limite de registros ou pelo teto
global de bytes. O escritor preserva todos os erros limitados e remove registros
diagnosticos excedentes de forma explicita ate respeitar o teto. Regras ambiguas, resultados
duplicados, referencias invalidas, severidades desconhecidas e PURLs invalidos
nao entram nessa lista; seus erros continuam bloqueantes. A lista e evidencia
parcial, nao matriz completa, nem prova de ausencia de outros achados.
Servicos sem erro podem aparecer para preservar registros validos; o documento
deve conter ao menos um erro e continua auditComplete=false e
dispositionsEvaluated=false. O tamanho total continua limitado a 32.768 bytes.
O validador le tambem o schema 1 historico, com seu conjunto fechado de campos.

Nenhum workflow, nome, retencao ou allowlist de upload foi alterado. O gate
permanece fail-closed, inclusive quando so parte dos registros e preservada.
As secoes seguintes documentam o baseline schema 1; os campos adicionais e
o advisory exato descritos acima sao as unicas extensoes desta revisao.

O Docker Scout 1.29.0 e fixado por checksum no workflow protegido. Seu comando
`cves --format sarif --output ...` exporta SARIF; a documentacao nao garante que
todos os identificadores de advisories sejam CVEs. SARIF 2.1.0 permite IDs opacos
e referencias por `ruleId`, `ruleIndex` ou `rule`. O contrato deste projeto e
deliberadamente mais restrito: uma run, regras no driver e `ruleId` CVE explicito.
Esta mudanca nao amplia esse contrato nem cria associacoes entre namespaces.

Fontes oficiais:
- [Docker Scout cves](https://docs.docker.com/reference/cli/docker/scout/cves/)
- [Release 1.29.0](https://github.com/docker/scout-cli/releases/tag/v1.29.0)
- [SARIF 2.1.0, secoes 3.27.5-3.27.7 e 3.49](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html)
- [Formato oficial GHSA](https://docs.github.com/en/code-security/concepts/vulnerability-reporting-and-management/github-advisory-database)

## Contrato de diagnostico

`scout-sarif.py` valida estrutura/tipos, versao 2.1.0, IDs, unicidade das regras,
severidades, PURLs no inventario e consistencia de indices explicitos. Nao resolve
IDs por indice, nao aceita outro namespace e nao ignora regras nao referenciadas
invalidas. JSON com membros duplicados ou constantes nao finitas e rejeitado.

Limites: 16.000.000 bytes por SARIF, profundidade 64 antes do decoder, 10.000
regras, 100.000 resultados, 128 caracteres por ID e 1.000 PURLs por regra.
O diagnostico permite 16 erros por servico, tres servicos e 32.768 bytes totais.
`truncated=true` sinaliza que outros erros existem; a coleta continua reprovada.

O arquivo separado `scout-diagnostic.json` possui contrato fechado validado por
`validate`: schemaVersion, kind=incomplete_sarif_diagnostic, auditComplete=false,
dispositionsEvaluated=false e services. Cada servico contem somente seu nome
controlado, manifest/config digests validos ou null, contagens, truncated e erros.
Cada erro permite somente codigo enumerado, indices, matchingRulePresent e
identifier. Este ultimo contem tipo controlado, comprimento textual ou null,
SHA-256 textual ou null e publicId ou null. Nenhuma chave adicional e permitida.

`publicId` permite apenas CVE, GHSA e ALPINE nos formatos fechados do modulo.
GHSA usa somente o alfabeto oficial `23456789cfghjmpqrvwx` nos tres grupos.
Isso identifica um formato publico, sem afirmar que o advisory existe. GHSA e
ALPINE continuam rejeitados pelo gate. Outros valores nunca sao exportados em
claro: somente tipo/comprimento/hash. O hash usa UTF-8, com surrogatepass para
strings JSON com surrogate isolado. Valores de outros tipos nao sao serializados
ou hasheados como conteudo. Mensagens, locations, caminhos, propriedades SARIF,
PURLs rejeitados e valores de severidade desconhecida nao entram no diagnostico.

Em falha SARIF, a coleta examina os outros servicos somente para acumular esses
diagnosticos limitados. O arquivo e gravado atomicamente fora de scout-input e
preservado antes da limpeza. Qualquer erro impede retorno de inventario parcial,
avaliacao de disposicoes e criacao de scout-report.json. O processo termina com
codigo nao zero. Falhas de identidade/inventario continuam sendo fatais; um
diagnostico ja gravado permanece explicitamente incompleto.

O artifact `scout-diagnostic-RUN-ATTEMPT` publica somente esse arquivo, por sete
dias, em etapa always separada. O artifact historico de auditoria continua com
seu nome e arquivo originais. Nao ha glob, diretorio, SARIF/SBOM bruto, OCI,
chave ou log na allowlist. As condicoes de owner/main, environment e disposicoes
humanas permanecem intactas.

## Limites da investigacao e futura coleta

No run 52782249877, a mensagem antiga podia indicar ID fora do formato CVE ou
resultado sem regra correspondente. Tipos incorretos tambem podiam causar
excecoes sem diagnostico. O SARIF original foi limpo e nenhum artifact de auditoria
foi criado; nao foi comprovada a causa exata, o namespace ou a severidade dos
registros adicionais. As fixtures deste patch nao sao reproducao desse SARIF.

Uma fixture sintetica de tres IDs no backend e um no frontend demonstra que uma
unica coleta diagnostica pode preservar quatro IDs publicos rejeitados sem aceitar
vulnerabilidades. Nao prova que os quatro registros reais sejam GHSA nem que os
totais de console correspondam a quatro advisories distintos. Um futuro resultado
truncado ou de namespace nao permitido continuara exigindo investigacao especifica.

A integracao deve ocorrer por PR independente, sem sincronizar o PR #43. Apos
autorizacoes de publicacao e merge, registrar a nova main e seus blobs confiaveis.
Somente depois de autorizacao propria, auditar o source run 52528079496/1 e o
artefato cifrado 18147636660, mantendo os tres digests originais. Revalidar antes
a expiracao e a proveniencia; nao regenerar ou substituir o artefato automaticamente.
Nenhuma disposicao adicional ou nova interpretacao de identificadores esta incluida
nesta melhoria. Aprovacao humana do environment continua obrigatoria.
