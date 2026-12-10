import RunPage from "./RunPage";

// Static export: one shell page; CloudFront/the API rewrite /runs/<id>/ to /runs/_/ and the client reads the id.
export function generateStaticParams() {
  return [{ id: "_" }];
}

export default function Page() {
  return <RunPage />;
}
