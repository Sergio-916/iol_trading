type PageStatusMessagesProps = {
  error: string | null
  success: string | null
}

export function PageStatusMessages({ error, success }: PageStatusMessagesProps) {
  return (
    <>
      {error ? <div className="status error">{error}</div> : null}
      {success ? <div className="status success">{success}</div> : null}
    </>
  )
}
