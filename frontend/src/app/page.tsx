export default async function Home() {
  let apiStatus = "indisponível";

  try {
    const response = await fetch(
      `${process.env.API_INTERNAL_URL ?? "http://localhost:8000"}/api/health`,
      { cache: "no-store" },
    );
    apiStatus = response.ok ? "conectada" : "com falha";
  } catch {
    apiStatus = "indisponível";
  }

  return (
    <main className="page">
      <section className="card">
        <p className="eyebrow">CloudWalk · Inteli</p>
        <h1>Help Desk</h1>
        <p className="intro">
          Ambiente inicial para a plataforma multi-marca de atendimento.
        </p>
        <div className="status">
          <span className={apiStatus === "conectada" ? "dot online" : "dot"} />
          API Django: {apiStatus}
        </div>
        <p className="next">
          Próxima etapa: implementar conversas, filas configuráveis e handoff
          humano sobre esta infraestrutura.
        </p>
      </section>
    </main>
  );
}
