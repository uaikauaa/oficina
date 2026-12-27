# Fontes do runtime Java

As fontes DejaVu 2.37 vêm do pacote Alpine font-dejavu 2.37-r6 presente na imagem oficial Temurin 21 JRE Alpine fixada no Dockerfile. O estágio font-source preserva essa origem antes da remoção do pacote e de fontconfig. A licença Bitstream Vera acompanha os arquivos.

fonts.sha256 identifica todos os TTF copiados. O build verifica os hashes e instala fontes, licença e configuração em /opt/oficina/fonts, com leitura para UID 10001 e escrita restrita ao proprietário root.

fontconfig.properties mapeia as cinco famílias lógicas e seus quatro estilos. Os argumentos sun.awt.fontconfig e sun.java2d.fontpath selecionam essa configuração. São propriedades da implementação OpenJDK e exigem revalidação após qualquer atualização do Java ou da base.

A qualificação deve verificar os hashes, a seleção e renderização de glifos portugueses nas 20 combinações, os três PDFs, healthcheck e mapas de bibliotecas da JVM. Expat, fontconfig e GNU coreutils devem estar ausentes do filesystem efetivo. A base OCI pode manter seus bytes em camadas inferiores.

Ao atualizar a origem, conferir a versão do pacote, a licença e os hashes e executar novamente a qualificação. Preservar configuração e fontes como somente leitura e evitar sobreposição por volumes.
