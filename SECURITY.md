# 🔒 Política de segurança

## Versões com correção

Só a [última versão](https://github.com/diegomichelsen/flow-observability/releases/latest) e a `main` recebem correções de segurança.

## Como avisar uma falha

**Não abra uma issue pública com os detalhes.** Use o aviso privado do GitHub:

👉 **[Relatar uma vulnerabilidade](https://github.com/diegomichelsen/flow-observability/security/advisories/new)**

Se o link não abrir o formulário, mande uma mensagem pelo [LinkedIn](https://www.linkedin.com/in/diegomichelsen/). Inclua:

- o que acontece e qual é o impacto;
- os passos para reproduzir;
- a versão ou o commit testado.

Este é um projeto de portfólio mantido por uma pessoa, sem prazo garantido de resposta. Avise antes de divulgar, para dar tempo de corrigir.

## O que já protege o projeto

| Proteção | Como funciona |
|---|---|
| Dados | todos os dados são fictícios |
| Segredos | ficam no `.env` local ou nos *secrets* do GitHub, nunca no código |
| Dependências | versões exatas; o Dependabot propõe as atualizações por pull request |
| Pull requests | testes automáticos rodam antes do merge |
| Docker | a API roda sem root e as portas só abrem na sua máquina |
| GitHub Actions | cada rotina tem só as permissões de que precisa |

> ⚠️ A API é uma demonstração local e **não tem autenticação**. Antes de publicar em um servidor, coloque login e HTTPS na frente.
