export function PageHead({ title, about }: { title: string; about: string }) {
  return (
    <div className="page-head">
      <h2>{title}</h2>
      <p className="dim">{about}</p>
    </div>
  )
}
