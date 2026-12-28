# Evidências dirigidas do Scout

O coletor scout-evidence.py interpreta OCI já validadas como dados e acrescenta directedEvidence à identidade usada por scout-report.py. O workflow usa o coletor da main confiável antes de remover os TARs temporários. A OCI e o código do PR não são executados.

scout-evidence.schema.json define uma whitelist fechada. A versão 1 contém manifestDigest, configDigest, filesystemSha256, layers com digest/size/mediaType/diffId, files, history, packages e versions. Os rótulos de files são fixos no coletor. Cada registro tem state absent, ou state file com target permitido, SHA-256 e tamanho. history registra esse estado após cada camada e os rótulos afetados por whiteouts. A versão do pacote vem do APK DB. As versões Next/semver vêm somente de package.json nos três caminhos fixos, com validação de formato.

A presença em packages indica inventário instalado. state file indica disponibilidade no caminho efetivo e resolução para um alvo autorizado. A resolução considera links em todos os componentes antes de classificar ausência. state inconclusive indica alvo ausente após atravessar um link. Destinos existentes fora da whitelist, ciclos e traversal reprovam a coleta. history distingue whiteouts diretos em whiteouts e remoções por ancestrais em ancestorWhiteouts. Um arquivo disponível pode ser carregável, mas este coletor estático não prova carregamento pela JVM nem aplicabilidade de CVEs. Ausência num caminho isolado exige avaliação conjunta de pacote, aliases e versões.

Os limites são 64 camadas, 300 mil membros no conjunto, 160 mil bytes serializados de evidência por imagem e 4 milhões de bytes no relatório. Rejeitam-se hashes divergentes, diff IDs inválidos, links para alvos fora da lista, ciclos, traversal e schema com campos adicionais. Configuração OCI é usada apenas para plataforma e diff IDs. Conteúdo de arquivos, ambiente, histórico OCI e listagens arbitrárias ficam fora da saída.

O relatório anterior permanece aceito quando directedEvidence está ausente. Quando presente, o schema e a identidade devem validar. A escrita do relatório continua antes da avaliação de disposições, que preserva a exigência humana para HIGH, CRITICAL e UNSPECIFIED.

O workflow altera somente uma chamada ao coletor. O pin upload-artifact da main foi preservado. Quando o PR #43 for atualizado sobre a main contendo esse hardening, sua atualização Node 24 poderá ser aplicada de forma independente. O hardening deve passar por PR próprio, revisão e autorização de merge. Depois, autorizar um único Scout da main atualizada com o source run e o artefato ainda válidos.

O artefato 18010383989 expira em 04/01/2027 às 00:48:33 UTC. Enquanto disponível, a main nova poderá auditar exatamente as mesmas OCI, após nova conferência. Se expirar, a cópia cifrada privada preserva a evidência, mas o preflight atual não aceita sua substituição por upload manual. Uma nova CI exige autorização explícita e novos run/attempt/artifact/digests. A semente do frontend também exige revalidação. Nenhuma CI deve ser repetida automaticamente.

Alterar a main poderá exigir atualizar a base do PR #43 e executar a CI novamente em momento autorizado. A proposta de hardening não altera sua branch ou seu SHA.
